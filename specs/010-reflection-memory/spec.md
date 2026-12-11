# 010 - Outcome-graded reflection memory

**Prepared:** 2026-12-10
**Status:** Draft; code lands in stacked PRs after this spec.
**Extends:** [spec 005](../005-persistent-memory/spec.md), whose seeding, snapshots, lineage and recency ranking are reused unchanged, and [spec 006](../006-time-cut-dataset/spec.md), whose `scoring.json` supplies outcomes.

## Outcome

Today `{past_memories}` holds Mem0's extract of each agent's own past report, with no
signal about whether the call made money. This spec adds a second memory style,
`REFLECT`: once a decision's outcome is public, the agent writes a short lesson graded
by that outcome, and later runs retrieve lessons instead of opinions. This follows
TradingAgents' reflection, adapted to point-in-time runs. `EXTRACT`, today's behavior,
stays the default, so the two styles can be compared as experiment arms.

Out of scope: changing what analysts see, reflection by analysts, lessons shared across
tickers, agents or output roots, and retroactive reflection on finished runs.

## Requirements

- RM-001: `RunConfig.memory_style` is `EXTRACT` (default) or `REFLECT`, recorded in run
  provenance. It applies only with `PERSISTENT` memory. `main.py` refuses an output root
  holding runs of another memory style, as it does for memory modes.
- RM-002: With `REFLECT`, agents do not add memories after their turns. The only
  memories written are lessons (RM-005). Retrieval, seeding and ranking follow spec 005.
- RM-003: A target run T reflects on source run S for date D only if S is eligible
  under spec 005 PM-003, has the same memory style and dataset hash, holds a final
  investment manager report, and D's exit date E is strictly before T. With weekly study dates, T reflects on the run two study dates earlier. A
  chain's first two dates have no lessons.
- RM-004: Outcomes come only from the bound dataset's hash-committed `scoring.json`,
  through one runtime function that refuses any row whose exit date is not before T.
  The ticker return is r = exit close / execution close - 1. The benchmark b is the
  equal-weight mean of r over the dataset's tickers for the same date. Excess return
  x = r - b. BUY is right when x > 0, SELL when x < 0, HOLD and REJECTED when |x| is at
  most the band (default 0.02, configurable: 2 percentage points of excess return over
  the one-week holding period, a design choice rather than a literature value). The
  decision is the first labeled decision/action/recommendation (any case) in the final
  report, else its only uppercase decision word; refused, unparsed or ambiguous
  decisions get no lesson.
- RM-005: Before seeding, T calls each memory agent's group model once with a
  reflection template validated against contract bindings. Its inputs are the agent's
  committed report for D, the four analyst reports for D, the final decision, r, b, x
  and the grade. It asks whether the call was right, which factors drove the outcome,
  what to change, and for a lesson of at most two sentences. A reply without its
  closing situation and lesson lines is logged and asked once more; if the second
  reply also lacks them, that agent gets no lesson and T continues. An agent with no
  committed report for D does not reflect.
- RM-006: Each lesson is stored with `infer=False` as
  `"<ticker> <D> | <situation summary> | excess <x> | <grade> | lesson: <text>"`,
  under `analysis_date = D`, the only metadata a spec 005 snapshot keeps; E and T are
  recorded with the reflection (RM-007). It enters T's snapshot, so later runs inherit
  it through spec 005 lineage. The worker refuses a lesson dated on or after T.
- RM-007: Each lesson is committed as a `reflection` event in T's run store with the
  agent, D, E, decision, excess return, grade, lesson (null when skipped) and the
  model's last raw reply. Reflection runs in its own failure stage before agent
  construction; any other reflection failure fails T.

## Acceptance

- A1: `EXTRACT` runs behave exactly as before; existing memory tests pass.
- A2: The outcome function refuses a row whose exit date equals or follows T.
- A3: Grading: with x = -0.03, BUY is wrong and SELL right; with x = 0.01 and band
  0.02, HOLD is right.
- A4: In a three-date `REFLECT` chain with offline models, run 3 holds a lesson about
  date 1 under date 1, run 2 holds none, and no run stores an extract.
- A5: A refused or unparsed source decision produces no lesson and does not fail T.
- A6: `main.py` refuses an output root that mixes memory styles.
- A7: A reflection reply without closing lines is retried once; the stored event keeps
  the accepted reply. Two such replies store no lesson and T still succeeds.

## Tradeoffs and risks

- Delay: lessons arrive two study dates after the decision, so each agent/ticker has
  at most 36 lessons over study-2's 38 dates.
- Cost: five extra model calls per run, each reading the four analyst reports
  (roughly +100K input tokens, to confirm in a smoke chain).
- Benchmark: equal-weight over the study tickers is a narrow, tech-heavy benchmark;
  it measures relative calls within the universe, not market timing.
- Model knowledge: the reflecting model may know what happened after E from its
  weights. Lessons use only r, b and x, but the free text can still leak.
