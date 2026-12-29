# 009 - Decision layer

**Prepared:** 2026-12-14
**Status:** Draft; code lands in stacked PRs after this spec.
**Extends:** [spec 001](../001-run-isolation/spec.md) (run store and provenance),
[spec 003](../003-participant-debates/spec.md) (debate rounds),
[spec 006](../006-time-cut-dataset/spec.md) (frozen copies and `scoring.json`) and
[spec 010](../010-reflection-memory/spec.md) (outcome function and grading).

## Outcome

Today the final decision is free text that the investment manager writes after calling
the stages it chooses, and the label is recovered later by regular expressions. This
spec makes the decision a typed, persisted result and adds the configurations of the
study:

| Configuration | Thesis | Stages | Decision |
|---|---|---|---|
| `A0` | A0 | One agent with the four analysts' tools; no sub-agent or debate | Free text |
| `A1` | A1 | Chosen by the investment manager (unchanged) | Free text |
| `A1S` | A1^S | A1's agents in a fixed Python order | Free text |
| `A2` | A2 | An orchestrator agent calls four analysts; then decision, policy | Schema-constrained LLM |
| `A3` | A3 | A2's committed evidence, replayed | Decision model |
| `A3T` | Not in the thesis yet | A2's committed evidence, replayed | LLM agent that may call the decision model |

`A1S` is the fixed-order base that the revising configurations start from. Out of
scope: the revision process itself, escalation to a debate or a person, failure-mode
tags, and the statistics of the analysis.

## Requirements

### Identity and telemetry

- DL-001: `RunConfig` gains `configuration` (default `A1`), `seed` (default 0) and
  `temperature` (default 0.0). Every agent, reflection, evidence and decision call sends
  both; the Mem0 worker's own calls do not. `A2` also requires policy limits, without a
  default. Provenance records them with each group's model, base URL and service tier.
  `main.py` binds an output root to them as it does to memory settings, so seeds and
  configurations never share a root. A root whose runs predate the temperature takes no
  new run.
- DL-002: Each model call attempt commits a `usage` event: agent, invocation, attempt,
  model, requested service tier, input tokens (cached ones included), output and cached tokens,
  duration and error class. Tokens are null when a failed call returned none.
  Reflection calls are included, with no invocation. Each tool call commits
  a `tool` event: agent, invocation, tool, duration and whether it failed. Spans carry
  the run ID as `run.id`. A run's agent cost is computed from these events alone; the
  Mem0 worker's own extraction and embedding calls are not covered.

### Outcomes and labels

- DL-003: Every run that reaches `SUCCEEDED` commits an `outcome` state key with one of
  `BUY`, `SELL`, `HOLD`, `ABSTAIN`, `REJECTED` or `FAILURE` and its cause. Run status
  stays operational: a refusal is a `SUCCEEDED` run with outcome `FAILURE`. A date whose
  attempts are exhausted has no run outcome and is counted as `FAILURE`.
- DL-004: `A1` and `A1S` take the outcome from one classifier of the final report,
  shared with spec 010 reflection: a refusal or a report with no single label is
  `FAILURE`, `REJECTED` or `NO-GO` is `REJECTED`. It never returns `ABSTAIN`. It reads
  the uppercase label under a decision heading, else a title-case one directly after a
  line-opening decision word and colon (`Recommendation: Hold`), unless it opens a menu or
  such lines disagree, else the only uppercase label in the opening. `A0` uses the same classifier, and `analyze_runs` reads its labels from it. A standalone agent run
  has no final report and commits no outcome.
- DL-005: With memory `OFF`, a chain records the failed date and continues with the
  next date. With `PERSISTENT` memory it still stops, because later seeds depend on it.
- DL-006: Two label functions coexist under distinct names: the spec 010 reflection
  grade, and the direction label of the study: `BUY` when the net return over the
  holding week exceeds +epsilon, `SELL` below -epsilon, else `HOLD`, on raw and on
  benchmark-excess returns. Epsilon and the cost per trade are parameters fixed before
  the confirmatory runs.

### Fixed order and harness configuration

- DL-007: `A1S` runs, in Python: the four analysts, the coordinator without tools, the
  research debate and manager, the trader, the risk debate and manager, and the
  investment manager without tools, which receives the committed reports in its
  message. Prompts are unchanged.
- DL-008: A frozen `HarnessConfig` holds, for `A1S`, `A2` and `A3`: which debates run,
  the rounds of each debate (a prefix of opening, rebuttal, clarification), memory mode,
  style and lessons retrieved, a prompt variant per agent, and the decision mechanism.
  Prompt variants are files beside `prompt.txt`. Its hash is the run's
  `harness_revision`. `A1` records a constant revision because the model chooses its
  stages.

### Structured harness (A2)

- DL-009: An orchestrator agent has the four analysts as tools and returns typed
  `Evidence`: per source a direction, strength, confidence and risk flags. The analysts
  keep their A1 prompts. The schema has no action or verdict field and the prompt ignores
  any transaction proposal in the reports. The evidence is a tool call through Strands
  structured output. It is refused until all four reports are committed; after that no
  analyst runs again, so the evidence always describes the saved reports. A reply that
  fails the schema gets the error back. The agent has at most six model turns.
  Without valid evidence the run fails and the chain retries the date. Python runs the
  next stages in a fixed order.
- DL-010: Risk metrics are computed without a model from the copy's `prices.json`
  (trailing 20- and 60-day volatility, 5- and 20-day return, 60-day drawdown) and
  the run's logged misses (refused or empty requests; a request served over a shortened
  or partly captured window does not count). The volatility limit applies to the 20-day value.
  Both limits are 90th percentiles, fixed before the confirmatory runs:
  `--max-volatility 0.68` (0.6785 rounded up; the seven study-2 tickers pooled, all
  daily bars before 2026-02-27) and `--max-misses 1` (the 266 memory-off A1 runs, so
  it comes from the study weeks; no returns or decisions were used).
  A third limit is `--max-drawdown 0.32` on the 60-day drawdown (0.3196 rounded up, by
  the volatility limit's rule and data). The `A2` runs were made without it, so the
  analysis applies it to their saved risk metrics and no run is repeated. Liquidity has
  no limit: each study ticker trades over US$7 billion a day.
- DL-011: A decision provider maps evidence and risk metrics to a `Decision`: action
  `BUY`, `HOLD` or `SELL`, a probability per action and the provider identity. The `A2`
  provider is the investment manager group's model, whose reply is the same kind of tool
  call and gives the three probabilities; the action is the most probable one, and a tie
  is `HOLD`. Its confidence is the stated top probability.
- DL-012: A pure `PolicyEngine` maps decision, risk metrics, calibration map and limits
  to the outcome: `REJECTED` on a volatility or drawdown limit, on more misses
  than the cap, or on a reply that fails the schema twice; `ABSTAIN` when
  calibrated confidence is below tau_low; otherwise the action. Until a calibration
  exists the map is the identity and tau_low is 0. The run commits `evidence`, `risk`,
  `decision` and `outcome`; its limits are in its configuration.
  The analysis also reports `A2` and `A3` with tau_low at 0.50 on the top probability:
  an authorized decision below it counts as `ABSTAIN`. The value was fixed on 2026-12-29,
  before any `A2` or `A3` return was compared, and no run is repeated for it.

### Decision model (A3)

No decision model is trained: `A3` asks a ready-made one through Strands decision models.

- DL-013: `A3` replays: it creates one run per committed `A2` run, reads that run's
  `evidence` and `risk`, and calls only the decision model and the policy engine, with
  `A2`'s limits. No analyst runs again. The run commits the same four results as `A2`
  and the source run ID. Another model version is another output root.
- DL-014: The state is the evidence and risk metrics alone, without ticker or date. The
  one question carries the criteria of `A2`'s decision prompt and the choices `BUY`,
  `HOLD` and `SELL`. The model must choose; the policy alone abstains. The action is
  the most probable one and a tie is `HOLD`, as in `A2`. The model named in the reply
  is the provider, and the call is a `usage` event.
- DL-015: The model is TypeSafe's hosted `jev-1.14.0`, whose key comes from
  `TYPESAFE_API_KEY`. Strands Decider was tried and rejected: it took over 30 seconds
  per answer on the study's computer.

### Decision model as an agent's tool (A3T)

Exploratory, after `A3`. In `A3` code always asks the decision model; `A3T` measures what
changes when an agent chooses whether to ask it.

- DL-022: `A3T` replays `A2`'s evidence as `A3` does (DL-013), with the same policy and
  limits. One agent on the investment manager group's model receives `A2`'s decision
  prompt and one tool, which asks the decision model the DL-014 question and returns its
  probabilities. The tool takes no argument, so the agent cannot change the question or
  the state. The prompt says that the tool exists and that using it is optional. The
  agent replies with `A2`'s three probabilities, in at most four model turns.
- DL-023: The run commits the tool's answer, or that it was not asked. The analysis
  reports how often the agent skips the tool, how often its action differs from the
  tool's, and the cost, invalid replies and disagreement between seeds against `A3`.

### Single-agent control (A0)

- DL-016: `A0` runs one agent, `single_agent`, on the investment manager group's
  model. Its tools are exactly the union of the four analysts' tools and it has no
  sub-agent or debate. Its prompt covers the analysts' topics and takes the decision
  criteria and output format from the investment manager's prompt, without the
  analysts' `FINAL TRANSACTION PROPOSAL` phrase. No existing prompt changes. Model
  settings, frozen copies, retries and the run store are A1's.
- DL-017: `A0` publishes `single_agent_report` and the alias
  `investment_manager_report`, so the classifier, reflection and the analysis read one
  key in every configuration. With memory it retrieves by date and ticker, because no
  analyst report exists before its first call, and stores as `single_agent`: extracts,
  or under `REFLECT` one graded lesson. An `A1` run never reflects as `single_agent`.
  Runs and output roots recorded before `configuration` existed are `A1`.

### Calibration (A2 and A3)

- DL-018: The 38 study weeks are split in order and never shuffled: development is weeks
  1 to 5, validation weeks 6 to 19, test weeks 20 to 38. Calibration quality and every
  A2 to A3 comparison are reported on the test weeks.
- DL-019: Each provider gets its own temperature-scaling map: one number, fitted on the
  validation weeks by minimum negative log-likelihood against the DL-006 excess-return
  labels. It never changes which action is most probable.
- DL-020: tau_low is chosen per provider on the validation weeks: of the values 0 to 0.95
  in steps of 0.05, the one with the highest accuracy on accepted decisions among those
  that accept at least half of the authorized ones; a tie takes the lowest. Map and
  tau_low are frozen before the test weeks are scored. The analysis applies both to saved
  probabilities, so no run is repeated.
- DL-021: The test weeks report the Brier score, negative log-likelihood, expected
  calibration error and coverage, before and after calibration.

## Acceptance

- A1: `A1` runs behave as before; existing tests pass.
- A2: Two output roots differing only in seed refuse to share a root, and a run records
  seed and temperature in provenance.
- A3: An offline model's token counts appear as `usage` events, a failed attempt
  included, and its tool calls as `tool` events.
- A4: The classifier maps a labelled fixture table (refusal, `NO-GO`, two labels, one
  label) to the expected outcomes, and spec 010 grading uses it.
- A5: With memory `OFF`, a date that fails all attempts is recorded and the next date
  runs.
- A6: An `A1S` run with offline models runs every stage once, in order, and the
  investment manager calls no tool.
- A7: A two-round debate from `HarnessConfig` synthesizes after two rounds.
- A8: Evidence with an action field is rejected by the schema.
- A9: The policy engine returns `REJECTED`, `ABSTAIN` and the action on three fixtures.
- A10: An `A3` replay of an offline `A2` run makes no analyst call, records the source
  run ID and commits the outcome.
- A11: A decision model's most probable choice is the action, and a tie is `HOLD`.
- A12: The request to a decision model holds no ticker or date.
- A13: An offline `A0` run calls one agent whose tools equal the union of the
  analysts' tools and commits both report keys. An `A0` `REFLECT` chain reflects once,
  as `single_agent`. `A0` is refused on an `A1` root, and a root claimed before
  `configuration` or `temperature` existed takes no new run.
- A14: On a fixture, changing a test week's return changes neither the fitted map nor
  tau_low.
- A15: A drawdown above its limit is `REJECTED`.
- A16: Two offline `A3T` replays, one whose agent asks the tool and one whose agent does
  not, both commit an outcome and record which it was.

## Tradeoffs and risks

- Confidence: gpt-oss reasons before answering, so the answer token's probability is
  about 1.0 and logprobs cannot serve as confidence (probe of 2026-12-14). Stated
  probabilities are cheap but unproven.
- Determinism: on Bedrock, temperature 0 repeated the same answer on one tier, but a
  different tier or the `logprobs` flag changed it. Each comparison pins one tier.
- `A1S` differs from `A1` in more than order: the coordinator and the investment
  manager lose their tools. Its contrast with `A1` is reported, not assumed zero.
- Extraction adds one call per run and can itself misread a report; its usage is
  counted and its output is committed for audit.
- Calibration: the vendor measured it on general tasks, not on stock decisions. The
  study measures it on its own weeks.
- Jev was released inside or after the study window. The state holds no ticker, date or
  report, which limits what it can recall, but its risk flags are free text and hint at
  the company in about 42 of the 266 `A2` runs ("iPhoneDependence"). Its weights are closed, so its results cannot be
  reproduced if the vendor retires the version. Results are exploratory.
