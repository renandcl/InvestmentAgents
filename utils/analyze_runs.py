"""Summarize a finished batch: decisions, failures, tokens, forward returns and leakage.

uv run python -m utils.analyze_runs --output-root data/runs/baseline-off --dataset-id study-2

Add --export PATH to write the per-run rows that the thesis figures are drawn from.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import statistics as st
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from agents.hooks.outcome import OutcomeLabel, RunOutcome, classify_report
from runtime.core.context import Configuration

ROOT = Path(__file__).resolve().parents[1]
POSITION = {"BUY": 1, "SELL": -1}
SPAN_SQL = """select trace_id, span_id, parent_span_id, name, status,
  json_extract(content, '$.attributes."gen_ai.usage.input_tokens"'),
  json_extract(content, '$.attributes."gen_ai.usage.output_tokens"'),
  json_extract(content, '$.attributes."gen_ai.usage.cache_read_input_tokens"')
  from spans where trace_id in ({})"""


def decision(text: str) -> str:
    """The stated label, or why there is none."""
    return named(classify_report(text))


def named(outcome: RunOutcome) -> str:
    if outcome.label == OutcomeLabel.FAILURE:
        return outcome.cause.upper()
    return "REJECT" if outcome.label == OutcomeLabel.REJECTED else outcome.label.value


def _ms(stamp: str) -> float:
    return datetime.fromisoformat(stamp).timestamp() * 1000


def load_runs(output_root: Path, tau_low: float = 0.0) -> list[dict[str, Any]]:
    runs = []
    for db in sorted(output_root.glob("*/*/run.sqlite3")):
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        identity, config, status, started, finished, error = con.execute(
            "select identity, config, status, started_at, finished_at, primary_error"
            " from run"
        ).fetchone()
        state = dict(con.execute("select key, value from state"))
        calls = con.execute(
            "select kind, details from events where kind in ('usage', 'tool')"
        ).fetchall()
        con.close()
        ident = json.loads(identity)
        configuration = json.loads(config).get("configuration", Configuration.A1)
        report = state.get("investment_manager_report") or ""
        if "outcome" in state and not report:
            typed = json.loads(state["outcome"])
            label = named(RunOutcome(OutcomeLabel(typed["label"]), typed["cause"]))
            if (
                typed["cause"] == "authorized"
                and json.loads(state["decision"])["confidence"] < tau_low
            ):
                label = OutcomeLabel.ABSTAIN.value
        else:
            label = decision(report)
        path = db.parent / "misses.json"
        misses = json.loads(path.read_text())["misses"] if path.exists() else []
        runs.append(
            {
                "run_id": db.parent.name,
                "ticker": ident["ticker"],
                "date": ident["current_date"],
                "status": status,
                "started": started,
                "finished": finished,
                "error": json.loads(error) if error else None,
                "decision": label,
                "trader": (
                    decision(state.get("trader_report") or "")
                    if configuration == Configuration.A1
                    else None
                ),
                "misses": sorted({f"{m['tool']}:{m['reason']}" for m in misses}),
                "calls": [(kind, json.loads(details)) for kind, details in calls],
                "followed_tool": followed_tool(state),
            }
        )
    return runs


def followed_tool(state: dict[str, str]) -> bool | None:
    """Whether an A3T run kept its tool's last action; None when it never asked."""
    consultations = json.loads(state.get("consultations", "[]"))
    if not consultations:
        return None
    decided = json.loads(state.get("decision", "null"))
    action = decided and decided["action"]
    return action == consultations[-1]["answer"]["action"]


def attach_usage(runs: list[dict[str, Any]], mlflow_db: Path) -> None:
    """Total each run's calls from its events, or from MLflow when it has none."""
    for run in runs:
        usage, agents = Counter(), Counter()
        for kind, call in run["calls"]:
            if kind == "tool":
                usage["tools"] += 1
                usage["tool_errors"] += call["failed"]
                continue
            tokens_in, tokens_out = (
                call["input_tokens"] or 0,
                call["output_tokens"] or 0,
            )
            usage["calls"] += 1
            usage["input"] += tokens_in
            usage["output"] += tokens_out
            usage["cached"] += call["cached_tokens"]
            agents[call["agent_id"]] += tokens_in + tokens_out
        run["usage"], run["agent_tokens"] = dict(usage), dict(agents)
        if run["finished"]:
            run["minutes"] = (_ms(run["finished"]) - _ms(run["started"])) / 60000
    if untracked := [r for r in runs if r["status"] == "SUCCEEDED" and not r["calls"]]:
        attach_traces(untracked, mlflow_db)


def attach_traces(finished: list[dict[str, Any]], mlflow_db: Path) -> None:
    con = sqlite3.connect(f"file:{mlflow_db}?mode=ro", uri=True)
    traces = con.execute("select request_id, timestamp_ms from trace_info").fetchall()
    for run in finished:
        lo, hi = _ms(run["started"]) - 5000, _ms(run["finished"])
        run["traces"] = [t for t, ts in traces if lo <= ts <= hi]
    ids = [t for r in finished for t in r["traces"]]
    spans = con.execute(SPAN_SQL.format(",".join("?" * len(ids))), ids).fetchall()
    con.close()
    by_trace: dict[str, dict[str, tuple]] = defaultdict(dict)
    for span in spans:
        by_trace[span[0]][span[1]] = span
    for run in finished:
        usage = Counter()
        agents = Counter()
        for trace in run["traces"]:
            index = by_trace[trace]
            for _, _, parent, name, status, tin, tout, tcache in index.values():
                if name.startswith("execute_tool"):
                    usage["tools"] += 1
                    usage["tool_errors"] += status == "ERROR"
                if name != "chat":
                    continue
                usage["calls"] += 1
                usage["input"] += int(tin or 0)
                usage["output"] += int(tout or 0)
                usage["cached"] += int(tcache or 0)
                node = index.get(parent)
                while node and not node[3].startswith("invoke_agent"):
                    node = index.get(node[2])
                agents[node[3].removeprefix("invoke_agent ") if node else "?"] += int(
                    tin or 0
                ) + int(tout or 0)
        run["usage"], run["agent_tokens"] = dict(usage), dict(agents)


def leakage(dataset: Path) -> dict[str, int]:
    manifest = json.loads((dataset / "manifest.json").read_text())
    cutoffs = {d["date"]: d["cutoff"].replace("Z", "+00:00") for d in manifest["dates"]}
    late: Counter = Counter()
    for key, copy in manifest["copies"].items():
        cutoff = datetime.fromisoformat(cutoffs[key.split("|")[1]])
        for name in copy["files"]:
            if name == "coverage.json":
                continue
            records = json.loads((dataset / "copies" / copy["key"] / name).read_text())
            for rec in records["records"]:
                public = datetime.fromisoformat(rec["public_at"].replace("Z", "+00:00"))
                late[name] += public > cutoff
    return dict(late)


def summary(values: list[float]) -> dict[str, float]:
    mean, sd = st.mean(values), st.stdev(values)
    return {"n": len(values), "mean": mean, "t": mean / (sd / math.sqrt(len(values)))}


def ratio(value: float, by: float | None, scale: float = 1.0) -> float | None:
    return value / by * scale if by else None


def portfolio(
    weights: dict[tuple[str, str], int],
    returns: dict[tuple[str, str], float],
    tickers: list[str],
    dates: list[str],
    bps: float,
) -> tuple[list[float], list[float]]:
    held = {t: 0 for t in tickers}
    out, turnover = [], []
    for i, day in enumerate(dates):
        gain = traded = 0.0
        for t in tickers:
            w = weights[(t, day)]
            gain += w * returns[(t, day)] / len(tickers)
            traded += abs(w - held[t]) / len(tickers)
            held[t] = w
        if i == len(dates) - 1:
            traded += sum(abs(w) for w in held.values()) / len(tickers)
        out.append(gain - traded * bps / 1e4)
        turnover.append(traded)
    return out, turnover


def indicators(weekly: list[float], turnover: list[float]) -> dict[str, float | None]:
    equity = peak = 1.0
    drawdown = 0.0
    for r in weekly:
        equity *= 1 + r
        peak = max(peak, equity)
        drawdown = min(drawdown, equity / peak - 1)
    n, mean = len(weekly), st.mean(weekly)
    sd = st.stdev(weekly) if n > 1 else None
    downside = math.sqrt(sum(min(0, r) ** 2 for r in weekly) / n)
    annual = equity ** (52 / n) - 1
    gains, losses = sum(r for r in weekly if r > 0), -sum(r for r in weekly if r < 0)
    return {
        "cumulative": equity - 1,
        "annual": annual,
        "volatility": sd * math.sqrt(52) if sd is not None else None,
        "sharpe": ratio(mean, sd, math.sqrt(52)),
        "sortino": ratio(mean, downside, math.sqrt(52)),
        "max_drawdown": drawdown,
        "calmar": ratio(annual, abs(drawdown)),
        "up_weeks": sum(r > 0 for r in weekly) / n,
        "profit_factor": ratio(gains, losses),
        "turnover": sum(turnover) / n * 52,
    }


def performance(ok: list[dict[str, Any]], scoring: Path, bps: float) -> dict[str, Any]:
    score = {(s["ticker"], s["date"]): s for s in json.loads(scoring.read_text())}
    ret = {k: s["exit_close"] / s["execution_close"] - 1 for k, s in score.items()}
    runs = {(r["ticker"], r["date"]): r for r in ok}
    tickers, dates = sorted({k[0] for k in runs}), sorted({k[1] for k in runs})
    for key, run in runs.items():
        run["return"] = ret[key]
    signals = {
        "harness_long_short": {
            k: POSITION.get(r["decision"], 0) for k, r in runs.items()
        },
        "harness_long_only": {k: int(r["decision"] == "BUY") for k, r in runs.items()},
        "trader_long_short": {k: POSITION.get(r["trader"], 0) for k, r in runs.items()},
        "always_long": {k: 1 for k in runs},
        "momentum": {
            (t, d): 0 if i == 0 else (1 if ret[(t, dates[i - 1])] > 0 else -1)
            for t in tickers
            for i, d in enumerate(dates)
        },
    }
    if not all(r["trader"] for r in ok):
        del signals["trader_long_short"]
    rows = [runs[k] for k in sorted(runs)]
    strategy = [POSITION.get(r["decision"], 0) * r["return"] for r in rows]
    directional = [r for r in rows if r["decision"] in POSITION]
    rng, beats = random.Random(0), 0
    for _ in range(5000):
        shuffled = []
        for t in tickers:
            own = [r for r in rows if r["ticker"] == t]
            labels = [POSITION.get(r["decision"], 0) for r in own]
            rng.shuffle(labels)
            shuffled += [w * r["return"] for w, r in zip(labels, own)]
        beats += st.mean(shuffled) >= st.mean(strategy)
    returns = {
        d: [r["return"] for r in rows if r["decision"] == d]
        for d in ("BUY", "SELL", "HOLD")
    }
    result: dict[str, Any] = {
        "by_decision": {d: summary(v) for d, v in returns.items() if len(v) > 1},
        "hit_rate": ratio(
            sum((r["return"] > 0) == (r["decision"] == "BUY") for r in directional),
            len(directional),
        ),
        "up_week_base_rate": sum(r["return"] > 0 for r in rows) / len(rows),
        "permutation_p": beats / 5000,
        "pooled": {},
        "per_ticker": {},
    }
    for name, weights in signals.items():
        result["pooled"][name] = indicators(
            *portfolio(weights, ret, tickers, dates, bps)
        )
        result["per_ticker"][name] = {
            t: indicators(*portfolio(weights, ret, [t], dates, bps)) for t in tickers
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument(
        "--mlflow-db", type=Path, default=ROOT / "data/mlflow/mlflow.db"
    )
    parser.add_argument("--cost-bps", type=float, default=10.0)
    parser.add_argument(
        "--tau-low",
        type=float,
        default=0.0,
        help="A2 and A3: count a decision whose top probability is lower as ABSTAIN.",
    )
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    runs = load_runs(ROOT / args.output_root, args.tau_low)
    attach_usage(runs, ROOT / args.mlflow_db)
    ok = [r for r in runs if r["status"] == "SUCCEEDED"]
    failed = [r for r in runs if r["status"] == "FAILED"]
    agents: Counter = Counter()
    for r in ok:
        agents.update(r["agent_tokens"])
    report = {
        "attempts": dict(Counter(r["status"] for r in runs)),
        "decisions": dict(Counter(r["decision"] for r in ok)),
        "trader_to_manager": {
            f"{a}->{b}": n
            for (a, b), n in Counter(
                (r["trader"], r["decision"]) for r in ok if r["trader"]
            ).items()
        },
        "failures": dict(
            Counter(
                f"{r['error']['agent_id']}/{r['error']['category']}" for r in failed
            )
        ),
        "minutes_median": st.median(r["minutes"] for r in ok),
        "tokens": {
            k: sum(r["usage"].get(k, 0) for r in ok)
            for k in ("input", "output", "cached")
        },
        "agent_token_share": {
            k: v / sum(agents.values()) for k, v in agents.most_common()
        },
        "followed_tool": dict(Counter(str(r["followed_tool"]) for r in ok)),
        "misses": dict(Counter(m for r in ok for m in r["misses"])),
        "late_records": leakage(ROOT / "data/datasets" / args.dataset_id),
        "performance": performance(
            ok, ROOT / "data/scoring" / args.dataset_id / "scoring.json", args.cost_bps
        ),
    }
    print(json.dumps(report, indent=1))
    if args.export:
        rows = [
            {
                "ticker": r["ticker"],
                "date": r["date"],
                "decision": r["decision"],
                "trader": r["trader"],
                "ret": r["return"],
                "minutes": r["minutes"],
                "tokens": r["usage"]["input"] + r["usage"]["output"],
            }
            for r in sorted(ok, key=lambda r: (r["ticker"], r["date"]))
        ]
        export = {"runs": rows, "agent_tokens": dict(agents.most_common())}
        args.export.write_text(json.dumps(export, indent=0))


if __name__ == "__main__":
    main()
