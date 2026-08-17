"""Stage 5 — schema-enforced structured capture.

The no-code original asked the model, in prose, to return sections in a particular
shape. That is a request, not a guarantee. Here the shape is a JSON Schema attached
to a tool, and generation is forced through it — plus two validation passes the
model cannot talk its way around:

  1. Schema validation, run independently of the API. Tool use makes malformed
     output rare, not impossible, and "rare" is not a guarantee either.
  2. Citation resolution. Every citation must name a real file in the corpus. A
     fabricated source is the single most damaging failure this system can have,
     and it is cheap to detect deterministically.

The two output types are captured in separate calls. Asking for both at once meant
one long, deeply-nested generation, which is exactly the condition under which a
model starts emitting arrays as strings and running out of room mid-entry. Smaller
asks are more reliable asks.

    python -m src.capture --type retirement
    python -m src.capture --type exit --dry-run    # schema + prompt, no API call
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path

from jsonschema import Draft202012Validator

from .ingest import CORPUS_DIR
from .interview import DEPARTURE_TYPES, OUTPUT_DIR, _format, knowledge_profile, run_interview
from .llm import USAGE, complete

# ---------------------------------------------------------------------------
# The contract
# ---------------------------------------------------------------------------

CITATION = {
    "type": "array",
    "minItems": 1,
    "maxItems": 4,
    "items": {"type": "string"},
    "description": "Source artifact filenames, exactly as given in the evidence.",
}

# maxLength is a real constraint, not decoration: it caps generation length, which
# is what keeps a call from running past its token budget and truncating mid-entry.
SOP_UPDATE_ITEM = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "maxLength": 100},
        "target_sop": {
            "type": "string",
            "maxLength": 20,
            "description": "SOP ID this affects (e.g. SOP-CP-100), or NEW if no SOP covers it.",
        },
        "change_type": {
            "type": "string",
            "enum": ["modify_parameter", "add_step", "add_condition", "new_procedure"],
        },
        "current_practice": {
            "type": "string",
            "maxLength": 400,
            "description": "What the departing person actually does. One or two sentences.",
        },
        "proposed_text": {
            "type": "string",
            "maxLength": 600,
            "description": "Procedural wording to add or change, written as an SOP step.",
        },
        "rationale": {"type": "string", "maxLength": 300},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "citations": CITATION,
    },
    "required": [
        "title", "target_sop", "change_type", "current_practice",
        "proposed_text", "rationale", "confidence", "citations",
    ],
    "additionalProperties": False,
}

CONTACT_ITEM = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "maxLength": 80},
        "organization": {"type": "string", "maxLength": 80},
        "role": {"type": "string", "maxLength": 80},
        "call_them_for": {"type": "string", "maxLength": 300},
        "why_it_matters": {"type": "string", "maxLength": 300},
        "successor_named": {
            "type": "boolean",
            "description": "True only if the corpus names who takes this over.",
        },
        "citations": CITATION,
    },
    "required": [
        "name", "organization", "role", "call_them_for",
        "why_it_matters", "successor_named", "citations",
    ],
    "additionalProperties": False,
}

SECTIONS = {
    "sop_updates": (SOP_UPDATE_ITEM, "Proposed changes or additions to documented procedure."),
    "contact_handoffs": (CONTACT_ITEM, "External or cross-functional relationships needing a successor."),
}

CAPTURE_SCHEMA = {
    "type": "object",
    "properties": {
        key: {"type": "array", "maxItems": 8, "description": desc, "items": item}
        for key, (item, desc) in SECTIONS.items()
    },
    "required": list(SECTIONS),
    "additionalProperties": False,
}


def tool_for(section: str) -> dict:
    """One tool per output type — a smaller ask the model can actually satisfy."""
    item, desc = SECTIONS[section]
    return {
        "name": f"record_{section}",
        "description": desc,
        "input_schema": {
            "type": "object",
            "properties": {section: {"type": "array", "maxItems": 8, "items": item}},
            "required": [section],
            "additionalProperties": False,
        },
    }


CAPTURE_SYSTEM = """You convert a knowledge-capture interview into structured records.

Rules:
- Every entry must be supported by the interview transcript or the evidence excerpts. \
Never introduce a fact, number, name, or date that does not appear there.
- Cite by artifact filename, copied exactly from the evidence labels.
- `proposed_text` must read like a procedure step someone could paste into an SOP, \
including any conditions and specific values. Be concise: respect the field length limits.
- Set `successor_named` to true only if the material explicitly names who takes over. \
Absence of a successor is itself a finding worth recording.
- Prefer fewer, well-evidenced entries over broad coverage. Omit anything you cannot cite.
- Emit arrays as JSON arrays, never as strings containing JSON."""


@dataclass
class CaptureResult:
    departure_type: str
    data: dict
    schema_errors: list[str] = field(default_factory=list)
    bad_citations: list[str] = field(default_factory=list)
    repairs: int = 0

    @property
    def valid(self) -> bool:
        return not self.schema_errors and not self.bad_citations


# ---------------------------------------------------------------------------
# Validation — independent of the model
# ---------------------------------------------------------------------------


def parse_array(value):
    """Recover a list from whatever the model actually emitted.

    Two failures are worth recovering rather than re-billing for: an array emitted
    as a JSON *string*, and that string being cut off mid-object. `raw_decode` walks
    the text and keeps every complete object, so a truncated generation still yields
    the entries that did finish instead of being thrown away whole.
    """
    if isinstance(value, list):
        return value
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        pass

    decoder, salvaged, i = json.JSONDecoder(), [], value.find("{")
    while i != -1:
        try:
            obj, end = decoder.raw_decode(value, i)
        except json.JSONDecodeError:
            break
        salvaged.append(obj)
        i = value.find("{", end)
    return salvaged or value


def coerce(data: dict) -> dict:
    return {k: parse_array(v) for k, v in data.items()}


def corpus_filenames() -> set[str]:
    return {p.name for p in CORPUS_DIR.rglob("*.md")}


def validate(data: dict) -> tuple[list[str], list[str]]:
    """Schema conformance, then citation resolution. Neither trusts the model."""
    errors = [
        f"{'/'.join(str(p) for p in e.absolute_path)}: {e.message[:160]}"
        for e in Draft202012Validator(CAPTURE_SCHEMA).iter_errors(data)
    ]

    known = corpus_filenames()
    bad = [
        c
        for entries in data.values()
        if isinstance(entries, list)
        for entry in entries
        if isinstance(entry, dict)
        for c in entry.get("citations", [])
        if c not in known
    ]
    return errors, sorted(set(bad))


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------


def _transcript(interview: dict) -> str:
    return "\n\n".join(
        f"Q: {ex['question']}\nA: {ex['answer']}" for ex in interview["exchanges"]
    )


def build_prompt(interview: dict, departure_type: str, section: str) -> str:
    dt = DEPARTURE_TYPES[departure_type]
    return (
        f"Departure type: {dt.label}\n{dt.emphasis}\n\n"
        f"=== INTERVIEW TRANSCRIPT ===\n{_transcript(interview)}\n\n"
        f"=== SUPPORTING EVIDENCE ===\n{_format(knowledge_profile(dt))}\n\n"
        f"Record only {section} using the record_{section} tool."
    )


def _call(prompt: str, section: str, label: str) -> dict:
    resp = complete(
        CAPTURE_SYSTEM,
        prompt,
        max_tokens=8000,
        tools=[tool_for(section)],
        # Forcing the tool is what turns "please return JSON" into a constraint.
        tool_choice={"type": "tool", "name": f"record_{section}"},
        label=label,
    )
    block = next(b for b in resp.content if b.type == "tool_use")
    return coerce(block.input)


def capture_section(interview: dict, departure_type: str, section: str, max_repairs: int = 1):
    """Generate one output type, validating and repairing once if it does not conform."""
    prompt = build_prompt(interview, departure_type, section)
    entries = _call(prompt, section, section).get(section, [])
    repairs = 0

    while repairs < max_repairs:
        errors, bad = validate({**{k: [] for k in SECTIONS}, section: entries})
        if not errors and not bad:
            break
        repairs += 1
        problems = "\n".join(
            f"- {e}" for e in errors + [f"unknown citation {c!r}" for c in bad]
        )[:1500]
        entries = _call(
            f"{prompt}\n\n=== YOUR PREVIOUS OUTPUT FAILED VALIDATION ===\n{problems}\n"
            "Return the corrected structure as a proper JSON array. Drop any entry you "
            "cannot cite to a filename that appears in the evidence.",
            section,
            f"repair {section}",
        ).get(section, [])

    return entries, repairs


def capture(interview: dict, departure_type: str) -> CaptureResult:
    data, repairs = {}, 0
    for section in SECTIONS:
        data[section], n = capture_section(interview, departure_type, section)
        repairs += n

    errors, bad = validate(data)
    return CaptureResult(departure_type, data, errors, bad, repairs)


def load_or_run_interview(departure_type: str, n_questions: int) -> dict:
    path = OUTPUT_DIR / f"interview_{departure_type}.json"
    if path.exists():
        return json.loads(path.read_text())
    from dataclasses import asdict

    interview = asdict(run_interview(departure_type, n_questions))
    OUTPUT_DIR.mkdir(exist_ok=True)
    path.write_text(json.dumps(interview, indent=2))
    return interview


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _entries(data: dict, key: str) -> list[dict]:
    """Only well-formed entries get rendered; malformed ones are the validator's job."""
    value = data.get(key)
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def show(result: CaptureResult) -> None:
    updates = _entries(result.data, "sop_updates")
    handoffs = _entries(result.data, "contact_handoffs")

    for u in updates:
        print(f"\n[{u['confidence'].upper():<6}] {u['target_sop']:<12} {u['change_type']}")
        print(f"  {u['title']}")
        print(f"  now      : {u['current_practice']}")
        print(f"  proposed : {u['proposed_text']}")
        print(f"  cites    : {', '.join(u['citations'])}")

    for c in handoffs:
        flag = "" if c["successor_named"] else "  << NO SUCCESSOR NAMED"
        print(f"\n{c['name']} — {c['organization']} ({c['role']}){flag}")
        print(f"  call for : {c['call_them_for']}")
        print(f"  cites    : {', '.join(c['citations'])}")

    status = "PASS" if result.valid else "FAIL"
    print(
        f"\nvalidation [{status}]: {len(updates)} sop updates, {len(handoffs)} handoffs | "
        f"schema errors {len(result.schema_errors)} | "
        f"unresolvable citations {len(result.bad_citations)} | "
        f"repairs {result.repairs}"
    )
    for e in result.schema_errors:
        print(f"  SCHEMA  {e}")
    for c in result.bad_citations:
        print(f"  CITE    {c!r} is not a corpus file")


def main() -> None:
    ap = argparse.ArgumentParser(description="Structured knowledge capture.")
    ap.add_argument("--type", default="retirement", choices=list(DEPARTURE_TYPES))
    ap.add_argument("-n", "--questions", type=int, default=6)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.dry_run:
        for section in SECTIONS:
            print(json.dumps(tool_for(section), indent=2))
        print(f"\ncorpus files citable: {len(corpus_filenames())}")
        return

    interview = load_or_run_interview(args.type, args.questions)
    result = capture(interview, args.type)

    # Save before rendering. A display bug must never destroy work you paid for.
    OUTPUT_DIR.mkdir(exist_ok=True)
    out = OUTPUT_DIR / f"capture_{args.type}.json"
    out.write_text(json.dumps(result.data, indent=2))

    show(result)
    print(f"\nsaved -> {out}\nusage: {USAGE}")


if __name__ == "__main__":
    main()
