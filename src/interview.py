"""Stage 4 — knowledge profile, tailored questions, and grounded answers.

Three steps. First, retrieval builds a *knowledge profile*: what this person
actually worked on, weighted by the departure type's time horizon. Second, Claude
turns that profile into interview questions aimed at the tacit knowledge the
artifacts imply but never state. Third, each question is answered — either
simulated from the corpus (default, so the Stage 7 eval is reproducible) or typed
in live by a human playing the departing person (`--interactive`).

    python -m src.interview --type retirement
    python -m src.interview --type exit --interactive
    python -m src.interview --type promotion --dry-run   # prompts only, no API calls
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .llm import USAGE, complete, text_of
from .store import Retrieved, retrieve

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output"

# Standing probes used to characterise a person's work. Retrieval, not an LLM call:
# deterministic, free, and it keeps the profile reproducible across eval runs.
PROBES = [
    "equipment settings and operating parameters",
    "incidents, failures, and troubleshooting",
    "decisions made and the reasoning behind them",
    "people, suppliers, and who to contact",
    "open, unresolved, or pending items",
    "workarounds and undocumented practices",
]


@dataclass
class DepartureType:
    key: str
    label: str
    window_days: int | None  # recency horizon for the knowledge profile
    emphasis: str  # steers question generation
    # Hits per probe. Scales with the horizon: a retirement has to cover years of
    # work, so a profile sized for a 60-day handoff would sample it far too thinly.
    per_probe: int = 3


DEPARTURE_TYPES = {
    d.key: d
    for d in [
        DepartureType(
            key="retirement",
            label="Retirement",
            window_days=None,  # full history: decades of context leave with them
            emphasis=(
                "This person is retiring after a long tenure and will not be reachable "
                "afterwards. Prioritise full-history and legacy capture: why long-standing "
                "practices exist, judgement calls made years ago and the reasoning behind "
                "them, failure modes learned the hard way, and every external relationship "
                "that needs a named successor. Assume nothing can be followed up later."
            ),
            per_probe=5,
        ),
        DepartureType(
            key="role_change",
            label="Internal role change",
            window_days=90,  # current state matters; they remain reachable
            emphasis=(
                "This person is moving to another role inside the same organisation and "
                "remains reachable for occasional questions. Prioritise current-state "
                "handoff: in-flight work, what is pending whose sign-off, commitments made "
                "to others, and what the successor must pick up in the first month. Deep "
                "history matters less than unfinished business."
            ),
        ),
        DepartureType(
            key="promotion",
            label="Promotion",
            window_days=120,
            emphasis=(
                "This person is being promoted and will stay adjacent to this work. The "
                "risk is not knowledge loss but invisible dependency — they will keep being "
                "pulled back for things only they can do. Prioritise identifying single "
                "points of failure: tasks, judgement calls, and relationships that no one "
                "else can currently cover, and what would have to be documented or taught "
                "for the team to stop escalating to them."
            ),
        ),
        DepartureType(
            key="exit",
            label="Leaving the company",
            window_days=60,
            emphasis=(
                "This person is leaving the company on a short runway and there will be no "
                "opportunity to follow up after their last day. Prioritise completeness and "
                "speed over depth: active commitments, credentials and access only they "
                "hold, external relationships with no internal backup, and anything "
                "in-flight that would stall or fail silently once they are gone."
            ),
        ),
    ]
}

QUESTION_SYSTEM = """You generate exit-interview questions for a departing industrial \
worker, from evidence of what they actually worked on.

Rules:
- Ground every question in the provided excerpts. Reference the specific equipment, \
setting, incident, or person the excerpt mentions.
- Target TACIT knowledge: the reasoning, thresholds, judgement calls, and failure modes \
the documents imply but never state. Do not ask questions the excerpts already answer.
- Ask about specifics, never generalities. Not "what are your best practices" but "you \
dropped the flap-tuck torque — how do you know when it is low enough?"
- One question per line, numbered. No preamble, no commentary."""

ANSWER_SYSTEM = """You are simulating the departing worker answering an interview question, \
speaking in their own voice: plain, technical, first person, no corporate polish.

Rules:
- Answer ONLY from the provided excerpts. Draw out the reasoning they imply, but invent \
no new facts, numbers, names, or dates.
- End the answer with a Sources line citing each excerpt used, exactly as labelled.
- If the excerpts do not support an answer, reply with exactly: NOT IN CORPUS
- 120 words maximum."""


@dataclass
class Exchange:
    question: str
    answer: str
    sources: list[str] = field(default_factory=list)


@dataclass
class Interview:
    departure_type: str
    window_days: int | None
    profile_sources: list[str]
    exchanges: list[Exchange] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Step 1 — knowledge profile
# ---------------------------------------------------------------------------


def knowledge_profile(dt: DepartureType) -> list[Retrieved]:
    """What did this person actually work on? Retrieval only — no LLM, no cost."""
    seen: dict[str, Retrieved] = {}
    for probe in PROBES:
        for hit in retrieve(
            probe, k=dt.per_probe, doc_type="artifact", window_days=dt.window_days
        ):
            seen.setdefault(hit.chunk_id, hit)
    return sorted(seen.values(), key=lambda h: h.metadata["date_int"])


def _format(hits: list[Retrieved]) -> str:
    """Excerpts labelled with their citation, provenance header stripped."""
    return "\n\n".join(f"[{h.citation}]\n{h.text.split(chr(10) * 2, 1)[-1]}" for h in hits)


# ---------------------------------------------------------------------------
# Step 2 — questions
# ---------------------------------------------------------------------------


def generate_questions(profile: list[Retrieved], dt: DepartureType, n: int = 6) -> list[str]:
    user = (
        f"Departure type: {dt.label}\n{dt.emphasis}\n\n"
        f"Generate exactly {n} questions.\n\n"
        f"=== EVIDENCE OF THEIR WORK ===\n{_format(profile)}"
    )
    raw = text_of(complete(QUESTION_SYSTEM, user, max_tokens=1200))
    return [re.sub(r"^\s*\d+[.)]\s*", "", ln).strip()
            for ln in raw.splitlines() if re.match(r"^\s*\d+[.)]", ln)][:n]


# ---------------------------------------------------------------------------
# Step 3 — answers
# ---------------------------------------------------------------------------


def answer_question(question: str, dt: DepartureType, k: int = 5) -> Exchange:
    """Re-retrieve per question, then answer strictly from what came back.

    Answering from the profile alone would cap quality at whatever the six generic
    probes happened to surface. A question-specific query finds the passage that
    actually bears on it — and gives us the citation set to check faithfulness against.
    """
    hits = retrieve(question, k=k, doc_type="artifact", window_days=dt.window_days)
    user = f"Question: {question}\n\n=== EXCERPTS ===\n{_format(hits)}"
    answer = text_of(complete(ANSWER_SYSTEM, user, max_tokens=600))
    cited = [h.citation for h in hits if h.metadata["source"] in answer]
    return Exchange(question=question, answer=answer, sources=cited or [h.citation for h in hits])


def run_interview(
    departure_type: str, n_questions: int = 6, interactive: bool = False
) -> Interview:
    dt = DEPARTURE_TYPES[departure_type]
    profile = knowledge_profile(dt)
    print(f"\n[{dt.label}] profile: {len(profile)} chunks, window={dt.window_days or 'full'}")

    questions = generate_questions(profile, dt, n=n_questions)
    interview = Interview(
        departure_type=dt.key,
        window_days=dt.window_days,
        profile_sources=sorted({h.metadata["source"] for h in profile}),
    )

    for i, q in enumerate(questions, 1):
        print(f"\nQ{i}. {q}")
        if interactive:
            typed = input("   your answer (blank = let the model answer): ").strip()
            if typed:
                interview.exchanges.append(Exchange(question=q, answer=typed, sources=["(live)"]))
                continue
        ex = answer_question(q, dt)
        print(f"   A. {ex.answer}")
        interview.exchanges.append(ex)

    return interview


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser(description="Run a simulated knowledge-capture interview.")
    ap.add_argument("--type", default="retirement", choices=list(DEPARTURE_TYPES))
    ap.add_argument("-n", "--questions", type=int, default=6)
    ap.add_argument("--interactive", action="store_true", help="answer the questions yourself")
    ap.add_argument("--dry-run", action="store_true", help="show profile + prompt, no API calls")
    args = ap.parse_args()

    dt = DEPARTURE_TYPES[args.type]

    if args.dry_run:
        profile = knowledge_profile(dt)
        print(f"[{dt.label}] window={dt.window_days or 'full'} | {len(profile)} profile chunks")
        for h in profile:
            print(f"  {h.citation}")
        print("\n--- question prompt ---\n")
        print(QUESTION_SYSTEM)
        print(f"\nDeparture type: {dt.label}\n{dt.emphasis}\n\n[{len(_format(profile))} chars of evidence]")
        return

    interview = run_interview(args.type, args.questions, args.interactive)

    OUTPUT_DIR.mkdir(exist_ok=True)
    out = OUTPUT_DIR / f"interview_{args.type}.json"
    out.write_text(json.dumps(asdict(interview), indent=2))
    print(f"\nsaved -> {out}")
    print(f"usage: {USAGE}")


if __name__ == "__main__":
    main()
