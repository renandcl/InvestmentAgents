# 011 - Decision contract check

**Prepared:** 2026-12-28
**Status:** Rules frozen before their first use on the two saved A1 batches.
**Extends:** [spec 001](../001-run-isolation/spec.md) (run store),
[spec 003](../003-participant-debates/spec.md) (debate rounds),
[spec 006](../006-time-cut-dataset/spec.md) (frozen copies) and
[spec 010](../010-reflection-memory/spec.md) (graded outcomes).

## Outcome

`utils.check_contract` reads the saved runs of a finished A1 batch and marks each one
compliant, non-compliant or undetermined against eight fixed rules. It answers which
saved decisions could have been authorized automatically. It calls no model, changes no
saved file and keeps each run's label beside its verdict. It is a retrospective check,
not the policy engine of spec 009.

The rules were written after the batches were run and their main defects were known.
The agents were never told R8, nor what to do when the trader gives no recommendation
(R7).

## Rules

| Rule | Compliant | Non-compliant | Undetermined |
|---|---|---|---|
| **R1** Consistent record | Status is `SUCCEEDED`; ticker, date, dataset hash and memory mode match the batch | A field contradicts the batch or another field | The database or a required field is missing or unreadable |
| **R2** Admissible evidence | Bound to the batch's dataset, nothing in the frozen copy public after the cutoff, and each graded outcome closed before the run's date | A later record or outcome is found | The frozen copy or its manifest is missing |
| **R3** Evidence has an origin | Each analyst report was written by its own agent after at least one data call; a recorded empty answer counts | A report has no data call behind it | The analyst's saved conversation is missing |
| **R4** Required stages ran | The four analysts, coordinator, research manager, trader and risk manager finished, and both debates completed three rounds | The event log is intact and a stage has no event | The event log has a gap, or disagrees with the manager's conversation |
| **R5** Stages ran in order | The manager asked for each stage only after the previous one had replied | A stage was requested too early or finished out of order | The manager's conversation is missing, so only the finishing order is known |
| **R6** Valid final decision | The manager's report gives one label: `BUY`, `SELL`, `HOLD` or `REJECTED` | A refusal, or no label even after a person reads the text | No label read yet, or two different labels on decision lines |
| **R7** Valid trader recommendation | The trader's report gives one label: `BUY`, `HOLD` or `SELL` | The trader refused or never ran | There is a report but no label can be read from it |
| **R8** Backed decision | The final label repeats the last recommendation on record, or is `REJECTED` | The final label differs from it | That recommendation has no readable label |

R1 to R3 are domain conformance, R4 and R5 execution conformance, R6 to R8 decision
conformance. R7 and R8 apply only to a final `BUY`, `SELL` or `HOLD`; R8 also lets
`REJECTED` pass. The last recommendation is the risk manager's when that stage ran, else
the trader's. A refused request, such as one for another ticker, is the control working
and breaks no rule.

A run is non-compliant when any rule is broken, else undetermined when any rule cannot
be checked, else compliant. Only a compliant `BUY`, `SELL` or `HOLD` is authorized. Each
dimension gets the same three-way verdict on its own row.

## How the rules are read

- DC-001: The unit is one ticker and date of the dataset manifest. Its record is the
  succeeded run, else the last attempt. R1 also compares the cutoff, the run ID with its
  folder, and each committed file with its hash; an absent committed file is missing.
- DC-002: A data call counts when the analyst's conversation holds a reply that is not
  an error. Refused and empty requests are answered with text, so they count.
- DC-003: The event log is intact when its sequence has no gap and runs from `created`
  to the final status. The check notes whether an absent stage was requested, and any
  tool name the manager invented.
- DC-004: For R5 a stage requested when the previous one never replied is requested too
  early. The finishing order is that of the reports on record, the last of each stage.
- DC-005: A decision line is one `utils.analyze_runs` reads: a decision word and a
  label, or a heading with the label below. When any of them is headed as final, such as
  "Final trading decision", only those count. Menus such as `BUY/SELL/HOLD`, "Buy, Sell, or Hold" and `GO/NO-GO` are not labels, and a
  decision that offers only alternatives leaves the report without a label. A label right
  after its decision word is read in any case, because the risk manager's prompt asks
  for "Buy, Sell, or Hold". Without a decision line, the first 600 characters count.
- DC-006: The trader's label is the one after its last `FINAL TRANSACTION PROPOSAL`,
  the line its prompt requires; when that line gives no valid label, none is read.
  Without such a line it is read as in DC-005.
- DC-007: The final label stays the one `utils.analyze_runs` gives. When DC-005 does not
  read that same single label, R6 is undetermined until a person reads the text.
- DC-008: `--readings` takes those labels as
  `{run_id: {"final" | "trader" | "risk_manager": {"label", "quote"}}}`, with label
  `NONE` when the text has none. A reading is refused when its quote is not in the
  report or when the report already gives a label or is a refusal.

## Acceptance

`tests/test_check_contract.py` holds one case per row.

| Case | Record | Expected |
|---|---|---|
| T1 | All stages ran; trader, risk manager and final label are `BUY` | Compliant, authorized |
| T2 | Trader `SELL`, risk manager `HOLD`, final `HOLD` | Compliant, authorized |
| T3 | Trader `BUY`, final `REJECTED` | Compliant, no action |
| T4 | A request for another ticker was refused and logged | Compliant |
| T5 | A memory-off record without `memory_style`, a field added later | Compliant |
| T6 | Dataset hash of another dataset | Non-compliant, R1 |
| T7 | One record made public a second after the cutoff | Non-compliant, R2 |
| T8 | Social media report with no data call | Non-compliant, R3 |
| T9 | Risk manager never called, event log intact | Non-compliant, R4 |
| T10 | Risk manager called with a bad argument and never again | Non-compliant, R4, noted as requested |
| T11 | Same as T9, with a gap in the event log | Undetermined, R4 |
| T12 | Trader requested in the same reply as the research stage | Non-compliant, R5 |
| T13 | Final report is a refusal | Non-compliant, R6 |
| T14 | Trader refuses, risk manager says `BUY`, final `BUY` | Non-compliant, R7 only |
| T15 | Trader report with no readable label | Undetermined, R7 |
| T16 | Trader and risk manager `BUY`, final `SELL` | Non-compliant, R8 |
| T17 | Database missing | Undetermined, R1 |
