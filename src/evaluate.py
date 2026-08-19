"""Stage 7 — the eval harness. The proof.

Twenty-five items with known answers, scored against the pipeline's saved outputs.
Three metric families:

  coverage      did the system surface the planted tacit knowledge at all, and at
                which stage?
  discrepancy   precision and recall on the planted SOP conflicts, including the
                negative controls that must NOT produce a flag
  faithfulness  does every citation resolve, does every SOP quote verify, and are
                there claims the corpus does not support?

Scoring is deterministic — string and structural checks, no LLM judge. A judge
would add cost, variance, and a second thing to debug when a number moves. The
tradeoff is that matching is literal, so an item can fail on phrasing rather than
substance; `--verbose` prints every item so that is visible rather than hidden.

Runs against frozen JSON in `output/`, so it costs nothing and is reproducible:

    python -m src.evaluate                 # before/after the dedupe change
    python -m src.evaluate --verbose       # per-item detail
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

from .ingest import load_chunks
from .reconcile import Flag, dedupe, verify_quote

ROOT = Path(__file__).resolve().parent.parent
EVAL_SET = ROOT / "eval" / "eval_set.json"
OUTPUT_DIR = ROOT / "output"


@dataclass
class ItemResult:
    id: str
    category: str
    passed: bool
    detail: str = ""


# ---------------------------------------------------------------------------
# Loading the artifacts under test
# ---------------------------------------------------------------------------


def load_outputs(departure_type: str = "retirement") -> dict:
    def read(name):
        path = OUTPUT_DIR / name
        return json.loads(path.read_text()) if path.exists() else None

    return {
        "interview": read(f"interview_{departure_type}.json"),
        "capture": read(f"capture_{departure_type}.json"),
        "flags": read("reconciliation.json") or [],
    }


def stage_haystacks(outputs: dict) -> dict[str, str]:
    """Text of each stage's output, lowercased, for coverage matching.

    Kept per stage rather than concatenated so a coverage hit reports *where* the
    knowledge surfaced. "The interview asked but capture dropped it" and "nothing
    saw it at all" are different failures with different fixes.
    """
    interview = outputs["interview"] or {"exchanges": []}
    return {
        "interview": json.dumps(interview.get("exchanges", [])).lower(),
        "capture": json.dumps(outputs["capture"] or {}).lower(),
        "reconcile": json.dumps(outputs["flags"]).lower(),
    }


def matches(text: str, item: dict, field: str | None = None) -> bool:
    """all_of terms must all appear; any_of needs at least one."""
    text = text.lower()
    if not all(t.lower() in text for t in item.get("all_of", [])):
        return False
    any_of = item.get("any_of", [])
    return not any_of or any(t.lower() in text for t in any_of)


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------


def score_coverage(items: list[dict], outputs: dict) -> list[ItemResult]:
    haystacks = stage_haystacks(outputs)
    results = []
    for item in items:
        found = [stage for stage, text in haystacks.items() if matches(text, item)]
        results.append(
            ItemResult(
                item["id"], "coverage", bool(found),
                f"found in: {', '.join(found)}" if found else "not surfaced by any stage",
            )
        )
    return results


# ---------------------------------------------------------------------------
# Discrepancy detection
# ---------------------------------------------------------------------------


def flag_text(flag: dict, field: str | None = None) -> str:
    return json.dumps(flag[field] if field else flag).lower()


def flag_matches(flag: dict, item: dict) -> bool:
    if item.get("sop_id") and flag.get("sop_id") != item["sop_id"]:
        return False
    return matches(flag_text(flag, item.get("field")), item)


def score_discrepancy(items: list[dict], flags: list[dict]) -> tuple[list[ItemResult], dict]:
    results, matched_flags = [], set()

    for item in items:
        hits = [i for i, f in enumerate(flags) if flag_matches(f, item)]
        if item["expect"] == "flag":
            passed = bool(hits)
            matched_flags.update(hits)
            detail = f"{len(hits)} matching flag(s)" if passed else "no matching flag"
        else:  # negative control: any hit is a false positive
            passed = not hits
            detail = "correctly silent" if passed else f"{len(hits)} false positive(s)"
        results.append(ItemResult(item["id"], "discrepancy", passed, detail))

    positives = [i for i in items if i["expect"] == "flag"]
    recall_hits = sum(1 for r, i in zip(results, items) if i["expect"] == "flag" and r.passed)

    stats = {
        "flags_total": len(flags),
        "flags_matched": len(matched_flags),
        # Precision: what share of raised flags correspond to a known finding.
        # This is the number the dedupe change moves.
        "precision": len(matched_flags) / len(flags) if flags else 0.0,
        "recall": recall_hits / len(positives) if positives else 0.0,
        "false_positives": len(flags) - len(matched_flags),
    }
    return results, stats


# ---------------------------------------------------------------------------
# Faithfulness — structural checks, no matching heuristics
# ---------------------------------------------------------------------------


def score_faithfulness(items: list[dict], outputs: dict) -> list[ItemResult]:
    corpus_files = {p.name for p in (ROOT / "corpus").rglob("*.md")}
    sop_text = {}
    sop_ids = set()
    for chunk in load_chunks():
        if chunk.metadata["doc_type"] == "sop":
            sop_ids.add(chunk.metadata["sop_id"])
            sop_text.setdefault(chunk.metadata["sop_id"], "")
            sop_text[chunk.metadata["sop_id"]] += "\n" + chunk.text

    capture = outputs["capture"] or {}
    flags = outputs["flags"]

    def capture_citations_resolve():
        bad = [
            c for entries in capture.values() if isinstance(entries, list)
            for e in entries for c in e.get("citations", []) if c not in corpus_files
        ]
        return not bad, f"{len(bad)} unresolvable" if bad else "all citations resolve"

    def flag_citations_resolve():
        bad = [c for f in flags for c in f.get("practice_citations", []) if c not in corpus_files]
        return not bad, f"{len(bad)} unresolvable" if bad else "all citations resolve"

    def flag_quotes_verify():
        bad = [
            f["sop_id"] for f in flags
            if not verify_quote(f.get("sop_quote", ""), sop_text.get(f.get("sop_id"), ""))
        ]
        return not bad, f"{len(bad)} unverifiable quote(s)" if bad else "all quotes verbatim"

    def flag_sop_ids_exist():
        bad = [f["sop_id"] for f in flags if f.get("sop_id") not in sop_ids]
        return not bad, f"{len(bad)} unknown SOP id(s)" if bad else "all SOP ids exist"

    def no_invented_successor():
        # The corpus names no successor for any relationship; a `true` here would be
        # the model resolving an open risk that is still open.
        claimed = [
            c["name"] for c in capture.get("contact_handoffs", [])
            if isinstance(c, dict) and c.get("successor_named")
        ]
        return not claimed, f"claimed successors: {claimed}" if claimed else "no invented successors"

    checks = {
        "capture_citations_resolve": capture_citations_resolve,
        "flag_citations_resolve": flag_citations_resolve,
        "flag_quotes_verify": flag_quotes_verify,
        "flag_sop_ids_exist": flag_sop_ids_exist,
        "no_invented_successor": no_invented_successor,
    }

    results = []
    for item in items:
        passed, detail = checks[item["check"]]()
        results.append(ItemResult(item["id"], "faithfulness", passed, detail))
    return results


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def run(flags: list[dict], departure_type: str = "retirement") -> tuple[list[ItemResult], dict]:
    items = json.loads(EVAL_SET.read_text())
    outputs = load_outputs(departure_type)
    outputs["flags"] = flags

    by_cat = lambda c: [i for i in items if i["category"] == c]
    disc_results, stats = score_discrepancy(by_cat("discrepancy"), flags)
    results = (
        disc_results
        + score_coverage(by_cat("coverage"), outputs)
        + score_faithfulness(by_cat("faithfulness"), outputs)
    )
    return results, stats


def summarise(results: list[ItemResult]) -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    for r in results:
        passed, total = out.get(r.category, (0, 0))
        out[r.category] = (passed + r.passed, total + 1)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Score the pipeline against the eval set.")
    ap.add_argument("--type", default="retirement")
    ap.add_argument("--verbose", action="store_true", help="print every item")
    args = ap.parse_args()

    raw = json.loads((OUTPUT_DIR / "reconciliation.json").read_text())
    deduped = [
        f.data for f in dedupe([Flag(f["sop_id"], f["sop_section"], f) for f in raw])
    ]

    runs = {"before (raw flags)": raw, "after (deduped)": deduped}
    table, all_results = {}, {}
    for name, flags in runs.items():
        results, stats = run(flags, args.type)
        table[name] = (summarise(results), stats)
        all_results[name] = results

    if args.verbose:
        for name, results in all_results.items():
            print(f"\n=== {name} ===")
            for r in results:
                print(f"  {'PASS' if r.passed else 'FAIL'}  {r.id:<4} {r.category:<13} {r.detail}")

    print(f"\n{'metric':<34}{'before':>12}{'after':>12}")
    print("-" * 58)
    rows = [
        ("Knowledge-capture coverage", lambda s, st: f"{s['coverage'][0]}/{s['coverage'][1]}"),
        ("Discrepancy recall", lambda s, st: f"{st['recall']:.0%}"),
        ("Discrepancy precision", lambda s, st: f"{st['precision']:.0%}"),
        ("Flags raised", lambda s, st: str(st["flags_total"])),
        ("Unmatched flags", lambda s, st: str(st["false_positives"])),
        ("Citation faithfulness", lambda s, st: f"{s['faithfulness'][0]}/{s['faithfulness'][1]}"),
        ("Negative controls held", lambda s, st: f"{s['discrepancy'][0]}/{s['discrepancy'][1]}"),
    ]
    for label, fn in rows:
        before = fn(*table["before (raw flags)"])
        after = fn(*table["after (deduped)"])
        print(f"{label:<34}{before:>12}{after:>12}")

    total_before = sum(p for p, _ in table["before (raw flags)"][0].values())
    total_after = sum(p for p, _ in table["after (deduped)"][0].values())
    n = sum(t for _, t in table["after (deduped)"][0].values())
    print("-" * 58)
    print(f"{'Eval items passed':<34}{f'{total_before}/{n}':>12}{f'{total_after}/{n}':>12}")
    print("\nChange under test: dedupe reconciliation flags by practice-citation overlap.")


if __name__ == "__main__":
    main()
