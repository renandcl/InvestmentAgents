# 012 - Harness revision

**Prepared:** 2026-12-29
**Status:** Draft; no code yet. Numbers marked P4 are fixed before the confirmatory runs.
**Extends:** [spec 009](../009-decision-layer/spec.md) (`HarnessConfig`, outcomes and usage)
and [spec 010](../010-reflection-memory/spec.md) (outcome function).

## Outcome

The revising configurations of the study change their own harness between study dates,
from the records of earlier runs. This spec defines how a harness is stored, how a
change is proposed and how it is kept or reverted:

| Configuration | Thesis | A proposed revision is |
|---|---|---|
| `AR` | A^R | Always applied |
| `AV` | A^V | Replayed first, then kept only if later outcomes confirm it |

The storage and comparison ideas come from Harness² (arXiv:2610.14224), which edits the
harness on every task. Here a revision happens only between dates, because each extra
run counts in the cost per decision.

Out of scope: changing the model, the data and its tools, the hard risk limits, the
resource limits or the scoring rules.

## Requirements

- HR-001: A harness version is a folder: `harness.json` (stages and their order, debate
  rounds, memory, output schemas, decision mechanism) and `prompts/<agent_id>.txt` for
  each prompt that differs from the agent's own. Its hash over all files is the run's
  `harness_revision`. A version never changes after a run used it.
- HR-002: The first version reproduces `A1S`. Python runs exactly the stages that
  `harness.json` lists.
- HR-003: At a revision point t, the reviser reads files exported from runs of its own
  output root dated before t: reports, outcomes, usage and tool events. A return is
  included only when its exit date is before t, through the spec 010 function.
- HR-004: The reviser is the study's own model. It returns one edit as new contents for
  one component, or keeps the current harness. The edit is stored as a diff against the
  current version.
- HR-005: Each revision has a record: component, diff, reason, target metric, predicted
  direction and the condition that reverts it. The metrics are the invalid-output rate,
  the cost per decision and the disagreement between repeated runs. Returns only guard
  against harm.
- HR-006: `AV` replays a candidate on earlier ticker-weeks and compares it with the
  recorded runs of the current version on the same ones. It is discarded if the
  invalid-output rate or the cost per decision rises.
- HR-007: After a window of later dates (P4), `AV` compares the predicted effect with
  the observed one, read against `A1` on the same ticker-weeks, and reverts a revision
  that is not confirmed. Reverting restores the earlier version's folder.
- HR-008: The reviser receives a revision's lesson only with its evidence: the runs
  compared and the observed effect. In `AR`, which checks nothing, it receives the
  records without a verdict. The lessons of spec 010 do not change.
- HR-009: The reviser's calls and all replays commit `usage` events and count in the
  configuration's cost. Discarded candidates are recorded too.

## Acceptance

- A1: Two folders that differ in one prompt have different hashes, and a run records its
  own.
- A2: A version without the risk debate runs every other stage once and no risk agent.
- A3: The reviser's input at t holds no run dated t or later and no return whose exit
  date is t or later.
- A4: An edit outside the listed components is refused.
- A5: "Keep the current harness" creates no new version.
- A6: With offline models, `AV` discards a candidate that raises cost and reverts an
  unconfirmed one; `AR` applies both.

## Open points

- The thesis says the revising harness starts from `A1`; HR-002 starts from `A1S`,
  because in `A1` the model may skip a stage that a revision added. The owner decides.
- P4: revision dates, replay sample, window, thresholds.
