# Knowledge Capture Agent

When an experienced person leaves, the knowledge that walks out with them is rarely the
knowledge anyone wrote down. It's the torque setting they quietly changed two years ago and
why, the supplier contact who takes their call, the failure mode they learned the hard way.
Exit interviews capture sentiment. They don't capture this.

This repo builds an agent that does: it reads a departing person's work artifacts, runs an
interview aimed at the knowledge those artifacts imply but never state, structures the result
with enforced schemas and verified citations, and — the part that makes it more than a
summarizer — **reconciles what they actually do against what the official SOPs say**.

It runs on synthetic data with deliberately planted ground truth, so every claim below is a
measured number rather than a demo anecdote.

```
Knowledge-capture coverage      11/11
Discrepancy recall               100%   (6 of 6 planted conflicts)
Discrepancy precision            100%   (73% before the change described below)
Citation faithfulness             5/5
Negative controls held            9/9
```

---

## 1. The no-code original

I built the first version of this in an industrial R&D setting, using a no-code agent builder on
top of an enterprise search platform the organisation already had. No code was written. The whole
thing was assembled from components that already existed: search over people's documents, emails
and project history; a chat assistant to reason over what came back; a report builder for output.

The pipeline was four prompt-defined steps:

1. **Retrieve**, scoped by recency — 30, 60 and 90-day windows over recently-touched documents,
   emails and notes, so the agent worked from what someone had actually been doing rather than
   everything they had ever touched.
2. **Read** the retrieved documents.
3. **Think** — a separate reasoning step before any output.
4. **Respond** in a fixed report structure, including a dedicated section for the technical
   learnings that would otherwise stay in someone's head.

Anti-hallucination was a plain-language instruction: *don't state anything the documents don't
support.* Output structure was a description of the sections I wanted. Guardrails were sentences.

It worked, and it was genuinely useful — a knowledge-capture workflow standing up in weeks with
no engineering resource. Two things about it stayed with me. The recency scoping was the right
instinct and it survives in this rebuild. And the fact that every guarantee in it was a request
rather than a constraint is the reason I rebuilt it.

## 2. What breaks when you try to trust it

"Guardrails were sentences" is the problem, and it's worth being specific about what
prompt-based guarantees actually fail to give you:

- **No schema enforcement.** The output format is a request, not a constraint. It holds until
  the day it doesn't, and nothing downstream can tell the difference.
- **No grounding guarantee.** A captured "fact" and a fabricated one are the same shape. There
  is no mechanism that says *this citation points at a document that exists*.
- **No evals.** You cannot answer "how many of the real discrepancies did it catch?" because
  there is no known answer set to check against.
- **No regression testing.** Change a prompt to fix one behaviour and you have no idea what
  else moved.
- **No way to trust a flagged SOP conflict.** In a regulated manufacturing environment, a
  system that proposes procedure changes and is *sometimes* right is worse than no system —
  it consumes reviewer attention and erodes trust in the flags that are correct.

The gap isn't capability. It's the absence of anything that would let you put it in front of a
quality organisation.

## 3. The hardened version

Same capability, rebuilt in ~1,950 lines of Python across seven modules, with the guarantees
that were missing.

### Synthetic corpora with planted ground truth — `corpus/`

15 work artifacts (emails, decision logs, incident write-ups, meeting notes) from a fictional
20-year packaging line technician, spanning six months, plus 6 official SOPs for the equipment
he runs. Planted deliberately:

- **6 places where practice departs from documented procedure** — three of which the artifacts
  never self-flag, so detection requires actually reading the SOP rather than looking for the
  word "SOP"
- **A confounded case**: the shrink-tunnel setpoint, where two artifacts disagree and the
  correct answer is a *conditional* rule, not either document's number
- **A negative control**: a genuine undocumented trick with no governing SOP at all
- Four key relationships and six open risks

Everything is invented. No real company, people, products or procedures.

### Section-aware ingestion — `src/ingest.py`

Chunks on document structure, not fixed width. Fixed-width chunking would cut the SOP
parameter table so that `45 N·m` and `flap-tuck servo torque` land in different chunks —
neither retrieves for a torque query, and the conflict becomes invisible for a reason that
never surfaces as an error. Every chunk carries filename, date, doc type, source role and SOP
ID, plus a provenance header so it is self-contained when it reaches the model.

*Verified: 21 documents → 40 chunks, zero content dropped, every ground-truth value intact in a
single chunk.*

### Recency-aware retrieval — `src/store.py`

Chroma with local embeddings, metadata filtering on document type and date. Two decisions worth
calling out:

- **Recency is anchored on the departure date**, not wall-clock today, so windows don't
  silently empty as the calendar moves past the departure.
- **SOPs are exempt from the recency filter.** They're effective-dated years back by nature; a
  naive 90-day window deletes the entire rulebook and reconciliation compares practice against
  nothing while reporting zero conflicts. This was a real bug, caught by a verification script
  rather than by an exception.

`retrieve_both_sides()` pulls the artifact side and SOP side with separate top-k budgets, so the
four artifacts about a torque change can't crowd out the single SOP section that governs it.

### Interview simulation — `src/interview.py`

Four departure types — retirement, internal role change, promotion, leaving the company — that
differ in time horizon and emphasis, not just wording:

| Type | Window | Profile size | Priority |
|---|---|---|---|
| Retirement | full history | 16 chunks | Legacy reasoning, named successors |
| Promotion | 120 days | 11 chunks | Single points of failure |
| Role change | 90 days | 9 chunks | In-flight work, pending sign-offs |
| Leaving | 60 days | 7 chunks | Access, commitments, no follow-up |

The profile is built by retrieval, not an LLM call: free, deterministic, and stable across eval
runs. Each answer re-retrieves against its own question. Unsupported questions must return the
literal string `NOT IN CORPUS`, so hallucination is countable rather than a matter of judgement.
`--interactive` lets a human answer as the departing person.

### Schema-enforced capture — `src/capture.py`

The direct fix for prompt-based guardrails. Output shape is a JSON Schema attached to a tool,
with `tool_choice` forcing generation through it. Then two checks the model cannot talk its way
around:

1. **Independent schema validation.** Forced tool use makes malformed output rare, not
   impossible — this repo hit it three times in real runs. Rare is not a guarantee.
2. **Citation resolution.** Every citation must name a file that exists in the corpus. A
   fabricated source is the most damaging failure available here, and it is detectable
   deterministically with no model in the loop.

Recovery is layered rather than fatal: stringified arrays are parsed, truncated arrays are
salvaged object-by-object, each entry is validated individually so one over-long field doesn't
discard a valid batch, and a bounded repair call feeds the validator's own errors back.

### SOP reconciliation — `src/reconcile.py`

The differentiator. Two decisions carry it:

**It iterates over SOPs, not over captured knowledge.** Driving from the capture step inherits
that step's recall — in a real run capture surfaced 2 of 6 conflicts, so 4 would have been
structurally invisible regardless of prompt quality. Walking the rulebook checks every documented
procedure against practice, which is what an auditor does. It also makes the negative control
pass by construction: an undocumented trick with no governing SOP has no row to be force-fitted
onto.

**Every flag must quote the SOP verbatim, and the quote is verified** against the real SOP text
before the flag counts. Failed quotes and unresolvable citations are marked untrusted and
excluded. A fabricated conflict is worse than a missed one, because it burns the reviewer's
trust in every other flag on the page.

Each flag carries: the SOP quote, the practice, artifact citations, a discrepancy type, a
severity, a suggested procedural update, and an `evidence_caveat` for when the artifacts
disagree with each other.

**The case that matters.** The shrink tunnel SOP fixes Zone 2 at 375°F. One artifact recommends
365°F in summer; a later incident records 365°F failing on a cold Monday after a weekend of air
conditioning. A pattern-matcher reads the first document and proposes changing 375 to 365 —
which would cause exactly the failure the second document describes. The system produced:

> **Caveat:** *"Operator explicitly states this is ambient-conditional, not a fixed alternative
> setpoint. Under-shrink incident on 2026-06-09 confirms that 365°F fails when plant ambient is
> cooler than expected."*
>
> **Suggested update:** *"Zone 2: 375°F standard. When sustained plant ambient temperature is
> elevated, Zone 2 may be reduced toward 365°F. Confirm adequate shrink coverage with a test
> bundle before relying on the reduced setpoint, especially after periods of cooler ambient."*

It kept the standard, scoped the exception, cited the failure, and added a verification step.
The eval asserts this explicitly: a fixed 365°F swap fails item N3 even though it would still
register as a correct detection.

### Eval harness — `src/evaluate.py`, `eval/eval_set.json`

25 items with known answers, scored deterministically against saved pipeline output. No LLM
judge: it would add cost, variance, and a second thing to debug when a number moves. Scoring
frozen JSON means the harness is free to run and reproducible.

- **9 discrepancy** — 6 planted conflicts, plus negative controls for the undocumented trick,
  the uninvolved SOP, and the confounded-variable trap
- **11 coverage** — planted tacit knowledge and every key contact, reporting *which stage*
  surfaced each one, because "the interview asked but capture dropped it" and "nothing saw it"
  are different bugs
- **5 faithfulness** — citations resolve, quotes verify, SOP IDs exist, no invented successors

## 4. The numbers

Change under test: **deduplicate reconciliation flags by practice-citation overlap.** Because
reconciliation walks section by section, several sections retrieve the same artifacts and each
independently raises the same finding — the torque change fired three times.

| Metric | Before | After |
|---|---|---|
| Knowledge-capture coverage | 11/11 | 11/11 |
| Discrepancy recall | 100% | 100% |
| **Discrepancy precision** | **73%** | **100%** |
| Flags raised | 11 | 6 |
| Unmatched flags | 3 | 0 |
| Citation faithfulness | 5/5 | 5/5 |
| Negative controls held | 9/9 | 9/9 |
| **Eval items passed** | **25/25** | **25/25** |

The honest part: **the first version of this fix broke recall to 71%.** It kept the longest SOP
quote in each cluster, which discarded the precise shrink-tunnel flag (`"Zone 2 (main shrink) |
375°F"`) in favour of a vague one about startup checks. Longest is not most specific. The
ranking now prefers severity, then a direct contradiction over softer framings, then quotes
containing an actual parameter value. The harness caught the regression before it shipped —
which is the entire argument for having one.

## 5. Running it

Install first — every command below needs the dependencies, including `evaluate`, which is
free to run but still imports the pipeline modules.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # add ANTHROPIC_API_KEY

python -m src.store --build                    # embed the corpora (local, no API cost)
python -m src.interview --type retirement      # generate and answer questions
python -m src.capture --type retirement        # schema-enforced structured records
python -m src.reconcile                        # flag SOP discrepancies
python -m src.evaluate                         # score it (no API cost)
```

Useful flags: `--interactive` to answer as the departing person, `--dry-run` on any stage to see
the prompts and schemas without spending anything, `--sop SOP-CP-100` to reconcile one procedure.
A full pipeline run costs roughly $0.35 on Sonnet. `python -m src.evaluate` makes no API calls.

**About the two reconciliation files.** `output/reconciliation.json` holds all 11 flags exactly as
raised — that is the "before" column in the table above. `output/reconciliation_deduped.json` holds
the 6 that survive deduplication and is the reviewable output. Both are committed so the
before/after numbers can be verified rather than taken on trust.

## 6. What I'd harden next

- **Prompt versioning and A/B testing.** Prompts are constants in source. They should be
  versioned artifacts with eval scores attached, so a change is a measured decision.
- **Retrieval-quality regression tests in CI.** The chunking and retrieval checks that caught
  the SOP recency bug were written as one-off scripts. They belong in a test suite that runs on
  every change.
- **Human-in-the-loop review for flagged SOP changes.** Nothing here should write to a
  procedure. Flags need an owner, a review state, and an audit trail — the system's job ends at
  a well-evidenced proposal.
- **Semantic dedupe.** Citation overlap is a good proxy and it got precision to 100% on this
  corpus. It would miss two flags describing the same practice from documents that don't share
  sources.
- **Calibrated severity.** Severity is currently the model's judgement against a rubric. It
  should be validated against how a quality organisation actually triages.
- **Scale.** 40 chunks fit comfortably in context, which makes retrieval quality easy to hide.
  The interesting version of this problem starts at ten thousand documents.

---

*Synthetic data throughout. No real organisation, people, products, or procedures.*
