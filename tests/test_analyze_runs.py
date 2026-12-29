import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from utils.analyze_runs import attach_usage, decision, load_runs, performance

DATES = ("2026-01-09", "2026-01-16", "2026-01-23")
CALLS = {"AAPL": ("BUY", "HOLD", "BUY"), "MSFT": ("HOLD", "HOLD", "HOLD")}
CLOSES = (110.0, 90.0, 105.0)


def write_run(folder, ticker, date, configuration, state, events=()):
    folder.mkdir(parents=True)
    with closing(sqlite3.connect(folder / "run.sqlite3")) as db, db:
        db.execute(
            "CREATE TABLE run (identity, config, status, started_at,"
            " finished_at, primary_error)"
        )
        db.execute(
            "INSERT INTO run VALUES (?, ?, 'SUCCEEDED', '', '', NULL)",
            (
                json.dumps({"ticker": ticker, "current_date": date}),
                json.dumps({"configuration": configuration}),
            ),
        )
        db.execute("CREATE TABLE state (key, value)")
        db.executemany("INSERT INTO state VALUES (?, ?)", state.items())
        db.execute("CREATE TABLE events (kind, details)")
        db.executemany("INSERT INTO events VALUES (?, ?)", events)


class AnalyzeRunsTests(unittest.TestCase):
    def test_a_label_is_read_on_or_below_its_heading(self):
        analysis = "Weekly prices and filings. " * 40
        for report, expected in (
            (f"{analysis}\n### Final decision\n\n**BUY**\n", "BUY"),
            (f"{analysis}\n**Action:**\n- SELL half the position", "SELL"),
            (f"{analysis}\nFinal decision: HOLD\nBUY adds risk.", "HOLD"),
            (f"{analysis}\n### Final decision\nThe HOLD case is weak.", "UNPARSED"),
            (
                f"{analysis}\n### Price action\n**SELL** pressure eased."
                "\n### Final decision: **BUY**",
                "BUY",
            ),
            (
                f"{analysis}\n### Price action\n**SELL** pressure eased."
                "\n### Final decision\n**BUY**",
                "BUY",
            ),
            (
                f"{analysis}\n### Earnings Results\nBUY ratings increased."
                "\n### Final Execution Decision\n**HOLD**",
                "HOLD",
            ),
            (
                f"Consensus: SELL\n{analysis}\n### Final Execution Decision\n**HOLD**",
                "HOLD",
            ),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(decision(report), expected)

    def test_a_single_agent_batch_is_scored_without_a_trader(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            scoring = []
            for ticker, calls in CALLS.items():
                for date, call, close in zip(DATES, calls, CLOSES):
                    state = {
                        "investment_manager_report": f"Decision: {call}",
                        "outcome": '{"label": "FAILURE", "cause": "unparsed"}',
                    }
                    write_run(root / ticker / date, ticker, date, "A0", state)
                    scoring.append(
                        {
                            "ticker": ticker,
                            "date": date,
                            "execution_close": 100.0,
                            "exit_close": close,
                        }
                    )
            path = root / "scoring.json"
            path.write_text(json.dumps(scoring), encoding="utf-8")
            result = performance(load_runs(root), path, bps=10.0)

        self.assertNotIn("trader_long_short", result["pooled"])
        self.assertEqual(set(result["by_decision"]), {"BUY", "HOLD"})
        self.assertIsNotNone(result["pooled"]["harness_long_short"]["sharpe"])
        flat = result["per_ticker"]["harness_long_short"]["MSFT"]
        self.assertIsNone(flat["sharpe"])

    def test_an_a2_run_is_read_from_its_committed_outcome(self):
        with TemporaryDirectory() as temporary:
            for date, label in zip(DATES, ("SELL", "REJECTED", "ABSTAIN")):
                cause = "authorized" if label == "SELL" else "limit"
                state = {
                    "outcome": json.dumps({"label": label, "cause": cause}),
                    "decision": json.dumps({"confidence": 0.45}),
                }
                folder = Path(temporary) / "AAPL" / date
                write_run(folder, "AAPL", date, "A2", state)
            runs = load_runs(Path(temporary))
            limited = load_runs(Path(temporary), tau_low=0.5)
        self.assertEqual(
            [(run["decision"], run["trader"]) for run in runs],
            [("SELL", None), ("REJECT", None), ("ABSTAIN", None)],
        )
        self.assertEqual(
            [run["decision"] for run in limited], ["ABSTAIN", "REJECT", "ABSTAIN"]
        )

    def test_an_a3t_run_shows_if_it_asked_and_followed_its_tool(self):
        asked = [{"answer": {"action": action}} for action in ("BUY", "SELL")]
        with TemporaryDirectory() as temporary:
            for date, action, consultations in zip(
                DATES, ("SELL", "BUY", "BUY"), (asked, asked, [])
            ):
                state = {
                    "outcome": json.dumps({"label": action, "cause": "authorized"}),
                    "decision": json.dumps({"action": action, "confidence": 0.6}),
                    "risk": json.dumps({"drawdown_60d": -0.1}),
                    "consultations": json.dumps(consultations),
                }
                folder = Path(temporary) / "AAPL" / date
                write_run(folder, "AAPL", date, "A3T", state)
            runs = load_runs(Path(temporary))
        self.assertEqual([r["followed_tool"] for r in runs], [True, False, None])

    def test_tokens_come_from_the_run_events(self):
        call = {"agent_id": "trader", "output_tokens": 5, "cached_tokens": 10}
        failed = {"agent_id": "trader", "output_tokens": None, "cached_tokens": 0}
        events = [
            ("usage", json.dumps(call | {"input_tokens": 30})),
            ("usage", json.dumps(failed | {"input_tokens": None})),
            ("tool", json.dumps({"failed": True})),
        ]
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / "AAPL" / DATES[0]
            write_run(folder, "AAPL", DATES[0], "A2", {}, events)
            [run] = runs = load_runs(Path(temporary))
            attach_usage(runs, Path("no-mlflow.db"))
        self.assertEqual(
            run["usage"],
            {"calls": 2, "input": 30, "output": 5, "cached": 10}
            | {"tools": 1, "tool_errors": 1},
        )
        self.assertEqual(run["agent_tokens"], {"trader": 35})

    def test_flat_and_one_week_batches_are_scored(self):
        for label, dates in (("HOLD", DATES), ("BUY", DATES[:1])):
            with self.subTest(label=label), TemporaryDirectory() as temporary:
                runs = [
                    {"ticker": "AAPL", "date": date, "decision": label, "trader": None}
                    for date in dates
                ]
                scoring = [
                    {
                        "ticker": "AAPL",
                        "date": date,
                        "execution_close": 100.0,
                        "exit_close": close,
                    }
                    for date, close in zip(dates, CLOSES)
                ]
                path = Path(temporary) / "scoring.json"
                path.write_text(json.dumps(scoring), encoding="utf-8")
                result = performance(runs, path, bps=10.0)
                self.assertEqual(result["hit_rate"], None if label == "HOLD" else 1.0)
                self.assertIsNone(result["pooled"]["harness_long_short"]["sharpe"])


if __name__ == "__main__":
    unittest.main()
