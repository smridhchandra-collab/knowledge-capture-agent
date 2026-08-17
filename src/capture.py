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
    "items": {"type": "string"},
    "description": "Source artifact filenames, exactly as given in the evidence.",
}

CAPTURE_SCHEMA = {
    "type": "object",
    "properties": {
        "sop_updates": {
            "type": "array",
            "description": "Proposed changes or additions to documented procedure.",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "target_sop": {
                        "type": "string",
                        "description": "SOP ID this affects (e.g. SOP-CP-100), or NEW if no SOP covers it.",
                    },
                    "change_type": {
                        "type": "string",
                        "enum": ["modify_parameter", "add_step", "add_condition", "new_procedure"],
                    },
                    "current_practice": {
                        "type": "string",
                        "description": "What the departing person actually does.",
                    },
                    "proposed_text": {
                        "type": "string",
                        "description": "Procedural wording to add or change, written as an SOP step.",
                    },
                    "rationale": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "citations": CITATION,
                },
                "required": [
                    "title", "target_sop", "change_type", "current_practice",
                    "proposed_text", "rationale", "confidence", "citations",
                ],
                "additionalProperties": False,
            },
        },
        "contact_handoffs": {
            "type": "array",
            "description": "External or cross-functional relationships needing a successor.",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "organization": {"type": "string"},
                    "role": {"type": "string"},
                    "call_them_for": {"type": "string"},
                    "why_it_matters": {"type": "string"},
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
            },
        },
    },
    "required": ["sop_updates", "contact_handoffs"],
    "additionalProperties": False,
}

CAPTURE_TOOL = {
    "name": "record_capture",
    "description": "Record captured knowledge as structured, citable entries.",
    "input_schema": CAPTURE_SCHEMA,
}

CAPTURE_SYSTEM = """You convert a knowledge-capture interview into structured records.

Rules:
- Every entry must be supported by the interview transcript or the evidence excerpts. \
Never introduce a fact, number, name, or date that does not appear there.
- Cite by artifact filename, copied exactly from the evidence labels.
- `proposed_text` must read like a procedure step someone could paste into an SOP, \
including any conditions and specific values.
- Set `successor_named` to true only if the material explicitly names who takes over. \
Absence of a successor is itself a finding worth recording.
- Prefer fewer, well-evidenced entries over broad coverage. Omit anything you cannot cite."""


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


def corpus_filenames() -> set[str]:
    return {p.name for p in CORPUS_DIR.rglob("*.md")}


def coerce(data: dict) -> dict:
    """Undo the one malformation that is benign: a JSON-encoded array as a string.

    Tool use constrains the model's output but is not a hard guarantee, and the
    most common miss is emitting `"[{...}]"` instead of `[{...}]`. That is a
    serialisation slip, not a content error, so it is safe to parse rather than
    pay for a retry. Anything else is a real failure and goes to `repair()`.
    """
    fixed = dict(data)
    for key in ("sop_updates", "contact_handoffs"):
        value = fixed.get(key)
        if isinstance(value, str):
            try:
                fixed[key] = json.loads(value)
            except json.JSONDecodeError:
                pass
    return fixed


def validate(data: dict) -> tuple[list[str], list[str]]:
    """Schema conformance, then citation resolution. Neither trusts the model."""
    errors = [
        f"{'/'.join(str(p) for p in e.absolute_path)}: {e.message}"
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


def build_prompt(interview: dict, departure_type: str) -> str:
    dt = DEPARTURE_TYPES[departure_type]
    evidence = _format(knowledge_profile(dt))
    return (
        f"Departure type: {dt.label}\n{dt.emphasis}\n\n"
        f"=== INTERVIEW TRANSCRIPT ===\n{_transcript(interview)}\n\n"
        f"=== SUPPORTING EVIDENCE ===\n{evidence}\n\n"
        "Record the captured knowledge using the record_capture tool."
    )


def _call(prompt: str, label: str = "capturing") -> dict:
    resp = complete(
        CAPTURE_SYSTEM,
        prompt,
        max_tokens=4000,
        tools=[CAPTURE_TOOL],
        # Forcing the tool is what turns "please return JSON" into a constraint.
        tool_choice={"type": "tool", "name": "record_capture"},
        label=label,
    )
    return next(b for b in resp.content if b.type == "tool_use").input


def capture(interview: dict, departure_type: str, max_repairs: int = 1) -> CaptureResult:
    """Generate, validate, and repair once if the payload does not conform.

    The repair loop exists because forced tool use is best-effort, not a hard
    guarantee — a real run produced a malformed payload during development. Feeding
    the validator's own error messages back is cheaper and more reliable than
    hoping a resample lands, and it bounds the failure instead of crashing on it.
    """
    prompt = build_prompt(interview, departure_type)
    data = coerce(_call(prompt))
    errors, bad = validate(data)
    repairs = 0

    while (errors or bad) and repairs < max_repairs:
        repairs += 1
        problems = "\n".join(f"- {e}" for e in errors + [f"unknown citation {c!r}" for c in bad])
        data = coerce(
            _call(
                f"{prompt}\n\n=== YOUR PREVIOUS OUTPUT FAILED VALIDATION ===\n{problems}\n"
                "Return the corrected structure. Drop any entry you cannot cite to a "
                "filename that appears in the evidence.",
                label=f"repair {repairs}",
            )
        )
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
        print(json.dumps(CAPTURE_TOOL, indent=2))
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
