"""Stage 6 — SOP reconciliation. The differentiator.

Where does the departing person's actual practice contradict, extend, or quietly
supersede the written procedure? Every flag names the SOP, quotes it verbatim,
cites the artifacts that evidence the practice, and proposes a specific update.

Two design decisions carry this stage:

**It iterates over SOPs, not over captured knowledge.** Driving from the capture
step would inherit that step's recall: in a real run capture surfaced two of five
planted conflicts, so three would have been invisible no matter how good the
reconciliation prompt was. Walking the rulebook instead means every documented
procedure gets checked against practice, which is what an auditor would actually do.
It also makes the negative control pass by construction — an undocumented trick with
no governing SOP has no SOP row to be force-fitted onto.

**A flag must quote the SOP verbatim.** The quote is checked against the real SOP
text before the flag is accepted. A fabricated conflict is worse than a missed one,
because it burns the reviewer's trust in every other flag.

    python -m src.reconcile                      # all SOPs
    python -m src.reconcile --sop SOP-CP-100     # one SOP, ~$0.03
    python -m src.reconcile --dry-run            # schema only, no API calls
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from jsonschema import Draft202012Validator

from .capture import corpus_filenames, parse_array
from .interview import OUTPUT_DIR
from .llm import USAGE, complete
from .store import Retrieved, get_collection, retrieve

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
TYPE_ORDER = {
    "contradiction": 0,
    "conditional_exception": 1,
    "sop_incomplete": 2,
    "undocumented_extension": 3,
}

FLAG_ITEM = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "maxLength": 140},
        "discrepancy_type": {
            "type": "string",
            "enum": [
                "contradiction",          # practice directly conflicts with a stated value
                "conditional_exception",  # SOP followed except under stated conditions
                "undocumented_extension", # practice adds a step the SOP omits
                "sop_incomplete",         # SOP states a fixed rule where practice is conditional
            ],
        },
        "sop_quote": {
            "type": "string",
            "maxLength": 300,
            "description": "Verbatim text copied from the SOP excerpt. Must match exactly.",
        },
        "practice": {
            "type": "string",
            "maxLength": 700,
            "description": "What the person actually does, per the artifacts.",
        },
        "practice_citations": {
            "type": "array",
            "minItems": 1,
            "maxItems": 4,
            "items": {"type": "string"},
            "description": "Artifact filenames evidencing the practice.",
        },
        "severity": {"type": "string", "enum": ["critical", "high", "medium", "low"]},
        "suggested_update": {
            "type": "string",
            "maxLength": 900,
            "description": "Proposed SOP wording, including any conditions.",
        },
        "evidence_caveat": {
            "type": "string",
            "maxLength": 400,
            "description": (
                "Where the artifacts disagree with each other or the practice is "
                "condition-dependent, state it. Write 'none' if the evidence is consistent."
            ),
        },
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": [
        "title", "discrepancy_type", "sop_quote", "practice", "practice_citations",
        "severity", "suggested_update", "evidence_caveat", "confidence",
    ],
    "additionalProperties": False,
}

FLAGS_SCHEMA = {
    "type": "object",
    "properties": {"flags": {"type": "array", "maxItems": 4, "items": FLAG_ITEM}},
    "required": ["flags"],
    "additionalProperties": False,
}

FLAGS_TOOL = {
    "name": "record_flags",
    "description": "Record discrepancies between documented procedure and actual practice.",
    "input_schema": FLAGS_SCHEMA,
}

RECONCILE_SYSTEM = """You compare one section of an official SOP against evidence of how \
an experienced worker actually operates, and flag genuine discrepancies.

Flag only when the artifacts show practice that differs from this SOP section. Return an \
empty flags array when practice matches the SOP, when the artifacts are about something \
this section does not govern, or when there is simply no evidence either way. Returning \
nothing is the correct and common answer — a fabricated conflict is worse than a missed one.

Rules:
- `sop_quote` must be copied character-for-character from the SOP excerpt provided. Never \
paraphrase it, and never quote a document that is not the SOP excerpt.
- Cite artifact filenames exactly as they appear in the evidence labels.
- If the artifacts disagree with each other, or the practice depends on a condition, say so \
in `evidence_caveat` and prefer `sop_incomplete` or `conditional_exception` over \
`contradiction`. Do NOT propose replacing a fixed SOP value with a different fixed value \
when the evidence shows the correct setting depends on conditions — that would encode a new \
error into the procedure.
- `suggested_update` must be procedural wording a reviewer could act on, including the \
conditions under which it applies.
- Severity reflects consequence: product/safety risk is critical or high; efficiency or \
housekeeping is medium or low.
- Be terse. `title` is a headline, `practice` is two or three sentences. Field length limits \
are enforced and an over-long flag is discarded, so brevity is not a style preference here."""


@dataclass
class Flag:
    sop_id: str
    sop_section: str
    data: dict
    quote_verified: bool = True
    bad_citations: list[str] = field(default_factory=list)

    @property
    def trusted(self) -> bool:
        return self.quote_verified and not self.bad_citations


@dataclass
class Reconciliation:
    flags: list[Flag] = field(default_factory=list)
    sop_sections_checked: int = 0
    schema_errors: list[str] = field(default_factory=list)

    @property
    def trusted_flags(self) -> list[Flag]:
        return [f for f in self.flags if f.trusted]


# ---------------------------------------------------------------------------
# Grounding checks — run without the model
# ---------------------------------------------------------------------------


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def verify_quote(quote: str, sop_text: str) -> bool:
    """Is this quote actually in the SOP, allowing only for whitespace reflow?

    Corpus text is hard-wrapped, so a quote spanning a line break will not match
    naively. Normalising whitespace is the necessary allowance; anything beyond
    that is the model rewriting the procedure it claims to be quoting.
    """
    return _normalise(quote) in _normalise(sop_text)


def check_flag(flag_data: dict, sop_chunk: dict, known_files: set[str]) -> Flag:
    return Flag(
        sop_id=sop_chunk["metadata"]["sop_id"],
        sop_section=sop_chunk["metadata"]["section"],
        data=flag_data,
        quote_verified=verify_quote(flag_data["sop_quote"], sop_chunk["text"]),
        bad_citations=sorted(
            {c for c in flag_data["practice_citations"] if c not in known_files}
        ),
    )


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def sop_chunks(sop_id: str | None = None) -> list[dict]:
    """Every SOP section, in a stable order — this is what we iterate over."""
    where = {"$and": [{"doc_type": "sop"}, {"sop_id": sop_id}]} if sop_id else {"doc_type": "sop"}
    rows = get_collection().get(where=where, include=["documents", "metadatas"])
    chunks = [
        {"id": i, "text": d, "metadata": m}
        for i, d, m in zip(rows["ids"], rows["documents"], rows["metadatas"])
    ]
    return sorted(chunks, key=lambda c: c["id"])


def _evidence(hits: list[Retrieved]) -> str:
    return "\n\n".join(
        f"[{h.metadata['source']}] ({h.metadata['date']})\n{h.text.split(chr(10) * 2, 1)[-1]}"
        for h in hits
    )


def reconcile_section(chunk: dict, k: int = 5) -> tuple[list[dict], list[str]]:
    """Compare one SOP section against the practice evidence most relevant to it."""
    sop_body = chunk["text"].split("\n\n", 1)[-1]
    # Query the artifact side with the SOP's own text: the procedure describes the
    # subject better than any handwritten query would, and no recency window is
    # applied because a contradiction from January is still a contradiction.
    hits = retrieve(sop_body, k=k, doc_type="artifact")

    user = (
        f"=== OFFICIAL SOP SECTION ===\n"
        f"{chunk['metadata']['sop_id']} — {chunk['metadata']['section']}\n\n{sop_body}\n\n"
        f"=== EVIDENCE OF ACTUAL PRACTICE ===\n{_evidence(hits)}\n\n"
        "Record any genuine discrepancies with the record_flags tool. An empty array is "
        "the right answer if practice does not differ from this section."
    )
    resp = complete(
        RECONCILE_SYSTEM,
        user,
        max_tokens=4000,
        tools=[FLAGS_TOOL],
        tool_choice={"type": "tool", "name": "record_flags"},
        label=f"{chunk['metadata']['sop_id']} {chunk['metadata']['section'][:22]}",
    )
    payload = next(b for b in resp.content if b.type == "tool_use").input

    # Same recovery as Stage 5: the array may arrive as a JSON string, possibly
    # truncated. Validate each flag on its own rather than rejecting the batch —
    # one over-long field should not discard the three flags that were fine.
    flags = parse_array(payload.get("flags", []))
    if not isinstance(flags, list):
        return [], [f"{chunk['id']}: flags is {type(flags).__name__}, not a list"]

    validator = Draft202012Validator(FLAG_ITEM)
    good, errors = [], []
    for i, flag in enumerate(flags):
        if not isinstance(flag, dict):
            errors.append(f"{chunk['id']}[{i}]: not an object")
            continue
        problems = [e.message[:150] for e in validator.iter_errors(flag)]
        (good if not problems else errors).append(
            flag if not problems else f"{chunk['id']}[{i}]: {'; '.join(problems)}"
        )
    return good, errors


def dedupe(flags: list[Flag]) -> list[Flag]:
    """Collapse flags that are the same finding seen from different SOP sections.

    Reconciliation walks section by section, so several sections can retrieve the
    same artifacts and each independently raise the same issue — the torque change
    fired three times in a real run. Two flags are the same finding when their
    practice citations overlap by half or more; the survivor is the one with the
    most specific SOP quote, since that is the flag a reviewer can act on.

    This is the Stage 7 before/after change: it does not affect recall, only the
    precision of the flag count.
    """
    def rank(f: Flag):
        # Which flag in a cluster survives, in order of what a reviewer needs:
        # consequence first; then a direct contradiction over a softer framing;
        # then a quote containing an actual parameter value; then the tighter quote.
        # Length alone is a bad proxy — the longest quote is often the vaguest.
        quote = f.data["sop_quote"]
        return (
            SEVERITY_ORDER[f.data["severity"]],
            TYPE_ORDER[f.data["discrepancy_type"]],
            0 if any(ch.isdigit() for ch in quote) else 1,
            len(quote),
        )

    kept: list[Flag] = []
    for flag in sorted(flags, key=rank):
        cites = set(flag.data["practice_citations"])
        duplicate = any(
            len(cites & set(k.data["practice_citations"])) / max(1, len(cites | set(k.data["practice_citations"]))) >= 0.5
            for k in kept
        )
        if not duplicate:
            kept.append(flag)
    return kept


def reconcile(sop_id: str | None = None, limit: int | None = None) -> Reconciliation:
    known = corpus_filenames()
    result = Reconciliation()

    for chunk in sop_chunks(sop_id)[:limit]:
        flags, errors = reconcile_section(chunk)
        result.schema_errors.extend(errors)
        result.sop_sections_checked += 1
        for f in flags:
            result.flags.append(check_flag(f, chunk, known))

    result.flags.sort(key=lambda f: SEVERITY_ORDER[f.data["severity"]])
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def show(result: Reconciliation) -> None:
    for f in result.flags:
        d = f.data
        mark = "" if f.trusted else "   [UNVERIFIED — NOT COUNTED]"
        print(f"\n{'=' * 78}")
        print(f"[{d['severity'].upper():<8}] {d['discrepancy_type']:<24} {f.sop_id}{mark}")
        print(f"  {d['title']}")
        print(f"  SOP says   : \"{d['sop_quote']}\"  ({f.sop_id} § {f.sop_section})")
        print(f"  In practice: {d['practice']}")
        print(f"  Evidence   : {', '.join(d['practice_citations'])}")
        if d["evidence_caveat"].strip().lower() not in ("none", ""):
            print(f"  Caveat     : {d['evidence_caveat']}")
        print(f"  Suggested  : {d['suggested_update']}")
        if not f.quote_verified:
            print("  !! sop_quote does not appear in the cited SOP section")
        for c in f.bad_citations:
            print(f"  !! citation {c!r} is not a corpus file")

    trusted = result.trusted_flags
    print(f"\n{'=' * 78}")
    print(
        f"{result.sop_sections_checked} SOP sections checked | "
        f"{len(trusted)} trusted flags | {len(result.flags) - len(trusted)} rejected "
        f"(bad quote or citation) | {len(result.schema_errors)} schema errors"
    )
    by_sop: dict[str, int] = {}
    for f in trusted:
        by_sop[f.sop_id] = by_sop.get(f.sop_id, 0) + 1
    for sop, n in sorted(by_sop.items()):
        print(f"  {sop}: {n}")

    # Failures are printed, never just counted: a silent rejection looks exactly
    # like a corpus with no discrepancies in it.
    for e in result.schema_errors:
        print(f"  SCHEMA  {e}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Reconcile captured practice against SOPs.")
    ap.add_argument("--sop", help="limit to one SOP ID, e.g. SOP-CP-100")
    ap.add_argument("--limit", type=int, help="only check the first N SOP sections")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.dry_run:
        print(json.dumps(FLAGS_TOOL, indent=2))
        print(f"\nSOP sections that would be checked: {len(sop_chunks(args.sop))}")
        return

    result = reconcile(args.sop, args.limit)

    def serialise(flags: list[Flag]) -> str:
        return json.dumps(
            [
                {"sop_id": f.sop_id, "sop_section": f.sop_section, "trusted": f.trusted, **f.data}
                for f in flags
            ],
            indent=2,
        )

    # Both states are written on purpose. `reconciliation.json` is every flag as
    # raised, which is what the eval harness scores as the "before" column;
    # `reconciliation_deduped.json` is the reviewable output after collapsing
    # duplicate findings. Keeping only one would make the eval table unverifiable.
    OUTPUT_DIR.mkdir(exist_ok=True)
    raw_path = OUTPUT_DIR / "reconciliation.json"
    deduped_path = OUTPUT_DIR / "reconciliation_deduped.json"
    raw_path.write_text(serialise(result.flags))
    deduped_path.write_text(serialise(dedupe(result.trusted_flags)))

    show(result)
    print(
        f"\nsaved -> {raw_path.name} ({len(result.flags)} flags as raised)"
        f"\n         {deduped_path.name} ({len(dedupe(result.trusted_flags))} after dedupe)"
        f"\nusage: {USAGE}"
    )


if __name__ == "__main__":
    main()
