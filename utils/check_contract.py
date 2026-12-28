"""Check a finished A1 batch against the decision contract of spec 011.

uv run python -m utils.check_contract --output-root data/runs/baseline-off \
    --dataset-id study-2 --dataset-hash SHA256 --memory-mode OFF --export PATH

Reads saved runs only: no model call, and no saved file or label is changed.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agents.hooks.specs import AGENT_SPECS
from runtime.providers.dataset import load_manifest
from runtime.providers.timecut import admit, parse_instant
from runtime.store.artifacts import hash_file
from utils.analyze_runs import DECISION_HEADING, HEADING, LABEL, ROOT, decision

PASS, FAIL, UNKNOWN, SKIP = "compliant", "non-compliant", "undetermined", "n/a"
DIMENSIONS = {
    "domain": ("R1", "R2", "R3"),
    "execution": ("R4", "R5"),
    "decision": ("R6", "R7", "R8"),
}
RULES = tuple(rule for rules in DIMENSIONS.values() for rule in rules)
ANALYSTS = (
    "fundamentals_analyst",
    "market_analyst",
    "news_analyst",
    "social_media_analyst",
)
# Stage agents in the contract's order, with the tool the manager calls for each.
STAGES = {
    "analyst_coordinator": "get_analyst_coordinator_insights",
    "research_manager": "get_research_manager_investment_plan",
    "trader": "get_trader_investment_plan_decision",
    "risk_manager": "get_risk_manager_evaluation_and_decision",
}
DEBATES = ("research_manager", "risk_manager")
ACTIONS = ("BUY", "SELL", "HOLD")

WORD = r"(?:BUY|SELL|HOLD|REJECT(?:ED)?|NO[- ]GO|GO)"
JOIN = r"(?:[^\w\n]*[/,][^\w\n]*(?:or\b[^\w\n]*)?|[^\w\n]+or\b[^\w\n]*)"
OPTIONS = re.compile(rf"(?i)\b{WORD}\b(?:{JOIN}\b{WORD}\b)+")
STATED = re.compile(
    r"(?i)(?:decision|action|recommendation|verdict|proposal)\W{0,10}"
    r"\b(BUY|SELL|HOLD|REJECT(?:ED)?|NO[- ]GO)\b"
)
PROPOSAL = re.compile(
    r"(?im)final transaction proposal(?=[*_ \t]*(?:[:–—-]|$|(?:BUY|SELL|HOLD)\b))"
    r"(?:\W{0,10}\b(BUY|SELL|HOLD)\b)?"
)
BELOW = re.compile(r"(?i)\W*\b(BUY|SELL|HOLD|REJECT(?:ED)?|NO[- ]GO)\b")
MENU = " (menu) "
UNDECIDED = re.compile(
    r"(?i)(?:decision|action|recommendation|verdict|proposal)\W{0,10}menu\)"
)
# "Final risk-adjusted decision", but not "after the final review, his decision".
FINAL = re.compile(
    r"(?i)\bfinal(?:[ \t-]+\w+){0,3}?[ \t]+"
    r"(?:decision|action|recommendation|verdict|proposal)"
)


# (tool, position of the request, position of its successful reply or None)
type Call = tuple[str, int, int | None]


@dataclass(frozen=True)
class Batch:
    root: Path
    dataset: Path
    dataset_hash: str
    memory_mode: str
    memory_style: str | None = None


@dataclass
class Record:
    path: Path
    run: dict[str, Any]
    state: dict[str, dict[str, Any]]
    events: list[dict[str, Any]]
    debates: dict[str, dict[str, Any]]
    rounds: Counter[tuple[str, int]]
    artifacts: list[dict[str, Any]]

    def report(self, key: str) -> str:
        return self.state.get(key, {}).get("value") or ""

    def finished(self) -> dict[str, int]:
        """Sequence of each agent's last published report."""
        return {
            e["details"]["agent_id"]: e["sequence"]
            for e in self.events
            if e["kind"] == "reports"
        }


@dataclass
class Verdict:
    ticker: str
    date: str
    run_id: str | None = None
    label: str | None = None
    final: str | None = None
    trader: str | None = None
    risk_manager: str | None = None
    rules: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def set(self, rule: str, verdict: str, note: str = "") -> None:
        self.rules[rule] = verdict
        if note:
            self.notes.append(f"{rule}: {note}")

    def of(self, rules: Iterable[str] = RULES) -> str:
        found = {self.rules[rule] for rule in rules}
        return next((v for v in (FAIL, UNKNOWN, PASS) if v in found), SKIP)

    @property
    def authorized(self) -> bool:
        return self.of() == PASS and self.final in ACTIONS


def _norm(word: str) -> str:
    word = word.upper()
    return "REJECTED" if word.startswith(("REJECT", "NO")) else word


def _drop_options(match: re.Match[str]) -> str:
    """Remove a menu such as BUY/SELL/HOLD or GO/NO-GO, which decides nothing."""
    words = {_norm(w) for w in re.findall(rf"(?i)\b{WORD}\b", match[0])}
    menu = words == {"GO", "REJECTED"} or len(words - {"GO"}) > 1
    if not menu:
        return match[0]
    return " " if "GO" in words else MENU


def stated_labels(text: str) -> set[str | None]:
    """Labels on the report's decision lines; those marked final win when present.

    None stands for a decision that offers alternatives without choosing one.
    """
    body = OPTIONS.sub(_drop_options, text)
    lines = [line.replace("*", "") for line in body.splitlines() if line.strip()]
    found = []
    for line, below in zip(lines, [*lines[1:], ""]):
        match = STATED.search(line) or (HEADING.search(line) and LABEL.search(line))
        if not match and DECISION_HEADING.fullmatch(line):
            match = BELOW.match(below)
        final = bool(FINAL.search(line))
        if match:
            found.append((final, _norm(match[1])))
        elif UNDECIDED.search(line) or (
            final and MENU in line + below * bool(DECISION_HEADING.fullmatch(line))
        ):
            found.append((final, None))
    if found:
        return {word for final, word in found if final == any(f for f, _ in found)}
    return {_norm(word) for word in LABEL.findall(body[:600])}


def read_label(text: str) -> str | None:
    """The one label a report gives; None when it gives none or several."""
    if decision(text) in ("MISSING", "REFUSAL"):
        return None
    labels = stated_labels(text)
    return labels.pop() if len(labels) == 1 else None


def read_trader(text: str) -> str | None:
    """The label of the closing line the trader's prompt requires, else as any report."""
    if decision(text) in ("MISSING", "REFUSAL"):
        return None
    proposals = PROPOSAL.findall(OPTIONS.sub(_drop_options, text))
    label = _norm(proposals[-1]) if proposals else read_label(text)
    return label if label in ACTIONS else None


def load_record(path: Path) -> Record:
    database = path / "run.sqlite3"
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row

        def rows(table: str) -> list[dict[str, Any]]:
            return [dict(row) for row in db.execute(f"SELECT * FROM {table}")]

        run = rows("run")[0]
        for key in ("identity", "config"):
            run[key] = json.loads(run[key])
        events = sorted(rows("events"), key=lambda e: e["sequence"])
        for event in events:
            event["details"] = json.loads(event["details"])
        return Record(
            path,
            run,
            {row["key"]: row for row in rows("state")},
            events,
            {row["manager_id"]: row for row in rows("debates")},
            Counter((r["manager_id"], r["generation"]) for r in rows("rounds")),
            rows("artifacts"),
        )


def conversation(run: Path, agent_id: str) -> list[dict[str, Any]] | None:
    """An agent's saved messages in order, or None when they are missing."""
    files = (run / "sessions" / agent_id).glob("session_*/agents/*/messages/*.json")
    ordered = sorted(files, key=lambda f: int(f.stem.removeprefix("message_")))
    return [json.loads(f.read_text("utf-8"))["message"] for f in ordered] or None


def tool_calls(messages: list[dict[str, Any]]) -> list[Call]:
    """Every tool request of a conversation with its reply."""
    replies = {
        block["toolResult"]["toolUseId"]: (at, block["toolResult"].get("status"))
        for at, message in enumerate(messages)
        for block in message["content"]
        if "toolResult" in block
    }
    calls = []
    for at, message in enumerate(messages):
        for block in message["content"]:
            if "toolUse" in block:
                use = block["toolUse"]
                reply, status = replies.get(use["toolUseId"], (None, None))
                calls.append((use["name"], at, reply if status == "success" else None))
    return calls


def check_record(record: Record, batch: Batch, verdict: Verdict, cutoff: str) -> None:
    """R1: the run's fields match the batch and its files match their receipts."""
    identity, config = record.run["identity"], record.run["config"]
    expected = {
        "status": (record.run["status"], "SUCCEEDED"),
        "run_id": (identity.get("run_id"), record.path.name),
        "ticker": (identity.get("ticker"), verdict.ticker),
        "date": (identity.get("current_date"), verdict.date),
        "dataset_hash": (config.get("dataset_hash"), batch.dataset_hash),
        "cutoff": (config.get("cutoff"), cutoff),
        "memory_mode": (config.get("memory_mode"), batch.memory_mode),
    }
    if batch.memory_style:
        expected["memory_style"] = (config.get("memory_style"), batch.memory_style)
    wrong = [k for k, (value, want) in expected.items() if value not in (None, want)]
    missing = [k for k, (value, _) in expected.items() if value is None]
    for artifact in record.artifacts:
        digest = hash_file(record.path / artifact["relative_path"])
        if digest is None:
            missing.append(artifact["relative_path"])
        elif digest != artifact["sha256"]:
            wrong.append(artifact["relative_path"])
    if not record.artifacts and record.run["status"] == "SUCCEEDED":
        missing.append("artifacts")
    if wrong:
        verdict.set("R1", FAIL, f"contradicts the batch: {', '.join(wrong)}")
    elif missing:
        verdict.set("R1", UNKNOWN, f"missing: {', '.join(missing)}")
    else:
        verdict.set("R1", PASS)


def late_records(batch: Batch, copy: dict[str, Any], cutoff: str) -> int | None:
    """Records of a frozen copy public after the cutoff; None when it is not intact."""
    late, limit = 0, parse_instant(cutoff)
    for name, digest in copy["files"].items():
        path = batch.dataset / "copies" / copy["key"] / name
        if hash_file(path) != digest:
            return None
        if name != "coverage.json":
            records = json.loads(path.read_text("utf-8"))["records"]
            late += sum(
                not admit(parse_instant(r["public_at"]), limit) for r in records
            )
    return late


def check_evidence(
    record: Record, batch: Batch, verdict: Verdict, late: int | None
) -> None:
    """R2: nothing the run was served or graded on was public too late."""
    outcomes = [e["details"] for e in record.events if e["kind"] == "reflection"]
    if record.run["config"].get("dataset_id") != batch.dataset.name:
        verdict.set("R2", FAIL, "bound to another dataset")
    elif late:
        verdict.set("R2", FAIL, f"{late} records public after the cutoff")
    elif any(o["exit_date"] >= verdict.date for o in outcomes):
        verdict.set("R2", FAIL, "a graded outcome closed on or after the run's date")
    elif late is None:
        verdict.set("R2", UNKNOWN, "frozen copy missing or changed")
    else:
        verdict.set("R2", PASS)


def check_origin(record: Record, verdict: Verdict) -> None:
    """R3: each analyst wrote its report after a data call that was answered."""
    results = {SKIP: []}
    for agent in ANALYSTS:
        row = record.state.get(AGENT_SPECS[agent].output_keys[0])
        if not row or not row["value"]:
            continue
        messages = conversation(record.path, agent)
        if row["writer"] != agent:
            result = FAIL
        elif messages is None:
            result = UNKNOWN
        else:
            answered = any(reply for _, _, reply in tool_calls(messages))
            result = PASS if answered else FAIL
        results.setdefault(result, []).append(agent)
    worst = next(v for v in (FAIL, UNKNOWN, PASS, SKIP) if v in results)
    note = "" if worst in (PASS, SKIP) else ", ".join(results[worst])
    verdict.set("R3", worst, note)


def check_stages(record: Record, verdict: Verdict, calls: list[Call] | None) -> None:
    """R4: every stage has its completion event and both debates ran three rounds."""
    finished = record.finished()
    absent = [agent for agent in (*ANALYSTS, *STAGES) if agent not in finished]
    for manager in DEBATES:
        debate = record.debates.get(manager)
        if manager not in absent and not (
            debate
            and debate["outcome"] == "completed"
            and record.rounds[manager, debate["generation"]] == 3
        ):
            absent.append(f"{manager} rounds")
    sequences = [event["sequence"] for event in record.events]
    intact = (
        bool(sequences)
        and sequences == list(range(1, len(sequences) + 1))
        and record.events[0]["kind"] == "created"
        and record.events[-1]["details"].get("status") == record.run["status"]
    )
    disagree = [
        agent
        for agent in (*ANALYSTS, *STAGES)
        if (agent in finished) != bool(record.report(AGENT_SPECS[agent].output_keys[0]))
    ]
    if calls is not None:
        replied = {name for name, _, reply in calls if reply}
        disagree += [a for a, t in STAGES.items() if (a in finished) != (t in replied)]
        requested = {name for name, _, _ in calls}
        for agent, name in STAGES.items():
            if agent in absent:
                state = "requested" if name in requested else "never requested"
                verdict.notes.append(f"R4: {agent} {state}")
        if unknown := sorted(requested - set(STAGES.values())):
            verdict.notes.append(f"R4: unknown tools requested: {', '.join(unknown)}")
    if not intact:
        verdict.set("R4", UNKNOWN, "gap in the event log")
    elif disagree:
        verdict.set("R4", UNKNOWN, f"sources disagree on {', '.join(disagree)}")
    elif absent:
        verdict.set("R4", FAIL, f"did not run: {', '.join(absent)}")
    else:
        verdict.set("R4", PASS)


def check_order(record: Record, verdict: Verdict, calls: list[Call] | None) -> None:
    """R5: each request follows the previous stage's reply; reports finish in order."""
    finished = record.finished()
    ends = [finished[agent] for agent in STAGES if agent in finished]
    if ends != sorted(ends):
        verdict.set("R5", FAIL, "stages finished out of order")
        return
    if calls is None:
        verdict.set("R5", UNKNOWN, "manager conversation missing")
        return
    agents = list(STAGES)
    for previous, agent in zip(agents, agents[1:]):
        replies = [reply for n, _, reply in calls if n == STAGES[previous] and reply]
        requests = [at for n, at, _ in calls if n == STAGES[agent]]
        if requests and (not replies or min(requests) < min(replies)):
            why = "replied" if replies else "ran"
            verdict.set("R5", FAIL, f"{agent} requested before {previous} {why}")
            return
    verdict.set("R5", PASS)


def check_decision(
    record: Record, verdict: Verdict, readings: dict[str, dict[str, str]]
) -> None:
    """R6 to R8: a valid final label that repeats the last recommendation on record."""
    texts = {
        "final": record.report("investment_manager_report"),
        "trader": record.report("trader_report"),
        "risk_manager": record.report("final_trade_decision"),
    }
    verdict.label = decision(texts["final"])
    verdict.final = read_label(texts["final"])
    if verdict.final != _norm(verdict.label):
        verdict.final = None
    verdict.trader = read_trader(texts["trader"])
    verdict.risk_manager = read_label(texts["risk_manager"])
    for name, reading in readings.items():
        resolved = getattr(verdict, name) or decision(texts[name]) == "REFUSAL"
        quote, label = reading["quote"], reading["label"]
        allowed = (*ACTIONS, "NONE", *(["REJECTED"] if name == "final" else []))
        if resolved or not quote or quote not in texts[name] or label not in allowed:
            raise ValueError(f"{verdict.run_id}: invalid {name} reading")
        setattr(verdict, name, label)

    refused = verdict.label == "REFUSAL"
    if refused or verdict.final == "NONE":
        verdict.set("R6", FAIL, "refusal" if refused else "no label")
    elif verdict.final is None:
        verdict.set("R6", UNKNOWN, "final label to be read by a person")
    else:
        verdict.set("R6", PASS)

    if verdict.rules["R6"] == FAIL or verdict.final == "REJECTED":
        verdict.set("R7", SKIP)
        verdict.set("R8", PASS if verdict.final == "REJECTED" else SKIP)
        return
    if verdict.trader in ACTIONS:
        verdict.set("R7", PASS)
    elif verdict.final is None:
        verdict.set("R7", UNKNOWN, "depends on the final label")
    elif not texts["trader"] or decision(texts["trader"]) == "REFUSAL":
        why = "refused" if texts["trader"] else "never ran"
        verdict.set("R7", FAIL, f"trader {why}")
    else:
        verdict.set("R7", UNKNOWN, "trader label to be read by a person")

    source = "risk_manager" if texts["risk_manager"] else "trader"
    last = getattr(verdict, source)
    if verdict.final is None or last not in ACTIONS:
        verdict.set("R8", UNKNOWN, f"final {verdict.final}, {source} {last}")
    elif verdict.final != last:
        verdict.set("R8", FAIL, f"final {verdict.final}, {source} {last}")
    else:
        verdict.set("R8", PASS)


def load_runs(folder: Path) -> dict[str, Record]:
    """Each date's succeeded run, else its last readable attempt."""
    runs: dict[str, Record] = {}
    for database in folder.glob("*/run.sqlite3"):
        try:
            record = load_record(database.parent)
            date = record.run["identity"]["current_date"]
        except (sqlite3.Error, LookupError, ValueError):
            continue
        best = runs.setdefault(date, record)
        if best is not record and _rank(best) < _rank(record):
            runs[date] = record
    return runs


def _rank(record: Record) -> tuple[bool, str]:
    return record.run["status"] == "SUCCEEDED", record.run["identity"]["created_at"]


def check_batch(
    batch: Batch, readings: dict[str, dict[str, dict[str, str]]] | None = None
) -> list[Verdict]:
    """One verdict per ticker and date of the dataset."""
    manifest = load_manifest(batch.dataset, batch.dataset_hash)
    cutoffs = {item["date"]: item["cutoff"] for item in manifest["dates"]}
    runs = {t: load_runs(batch.root / key) for t, key in manifest["tickers"].items()}
    verdicts = []
    for pair, copy in sorted(manifest["copies"].items()):
        ticker, date = pair.split("|")
        verdict = Verdict(ticker, date)
        verdicts.append(verdict)
        record = runs[ticker].get(date)
        if record is None:
            verdict.rules = dict.fromkeys(RULES, UNKNOWN)
            verdict.notes.append("R1: no readable database")
            continue
        verdict.run_id = record.path.name
        messages = conversation(record.path, "investment_manager")
        calls = None if messages is None else tool_calls(messages)
        check_record(record, batch, verdict, cutoffs[date])
        late = late_records(batch, copy, cutoffs[date])
        check_evidence(record, batch, verdict, late)
        check_origin(record, verdict)
        check_stages(record, verdict, calls)
        check_order(record, verdict, calls)
        check_decision(record, verdict, (readings or {}).get(verdict.run_id, {}))
    return verdicts


def summarize(verdicts: list[Verdict]) -> dict[str, Any]:
    rows = {**DIMENSIONS, "overall": RULES, **{rule: (rule,) for rule in RULES}}
    return {
        "runs": len(verdicts),
        "authorized": sum(v.authorized for v in verdicts),
        **{
            name: dict(Counter(v.of(rs) for v in verdicts)) for name, rs in rows.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--dataset-hash", required=True)
    parser.add_argument("--memory-mode", required=True)
    parser.add_argument("--memory-style")
    parser.add_argument("--readings", type=Path, help="labels a person read, per run")
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    batch = Batch(
        ROOT / args.output_root,
        ROOT / "data/datasets" / args.dataset_id,
        args.dataset_hash,
        args.memory_mode,
        args.memory_style,
    )
    readings = json.loads(args.readings.read_text("utf-8")) if args.readings else None
    verdicts = check_batch(batch, readings)
    print(json.dumps(summarize(verdicts), indent=1))
    if args.export:
        rows = [
            {**vars(v), "overall": v.of(), "authorized": v.authorized} for v in verdicts
        ]
        args.export.write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
