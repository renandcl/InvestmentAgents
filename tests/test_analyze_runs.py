import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from utils.analyze_runs import decision, load_runs, performance

DATES = ("2026-01-09", "2026-01-16", "2026-01-23")
CALLS = {"AAPL": ("BUY", "HOLD", "BUY"), "MSFT": ("HOLD", "HOLD", "HOLD")}
CLOSES = (110.0, 90.0, 105.0)


class AnalyzeRunsTests(unittest.TestCase):
    def test_a_label_is_read_on_or_below_its_heading(self):
        analysis = "Weekly prices and filings. " * 40
        for report, expected in (
            (f"{analysis}\n### Final decision\n\n**BUY**\n", "BUY"),
            (f"{analysis}\n**Action:**\n- SELL half the position", "SELL"),
            (f"{analysis}\nFinal decision: HOLD\nBUY adds risk.", "HOLD"),
            (f"{analysis}\n### Final decision\nThe HOLD case is weak.", "UNPARSED"),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(decision(report), expected)

    def test_a_single_agent_batch_is_scored_without_a_trader(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            scoring = []
            for ticker, calls in CALLS.items():
                for date, call, close in zip(DATES, calls, CLOSES):
                    run = root / ticker / date
                    run.mkdir(parents=True)
                    with closing(sqlite3.connect(run / "run.sqlite3")) as db, db:
                        db.execute(
                            "CREATE TABLE run (identity, config, status, started_at,"
                            " finished_at, primary_error)"
                        )
                        db.execute(
                            "INSERT INTO run VALUES (?, ?, 'SUCCEEDED', '', '', NULL)",
                            (
                                json.dumps({"ticker": ticker, "current_date": date}),
                                json.dumps({"configuration": "A0"}),
                            ),
                        )
                        db.execute("CREATE TABLE state (key, value)")
                        db.execute(
                            "INSERT INTO state VALUES ('investment_manager_report', ?)",
                            [f"Decision: {call}"],
                        )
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


if __name__ == "__main__":
    unittest.main()
