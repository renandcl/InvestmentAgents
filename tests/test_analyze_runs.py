"""Offline checks of the batch analysis on A0 runs, which have no trader report."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from utils.analyze_runs import decision, performance

DATES = ("2026-01-02", "2026-01-09", "2026-01-16")


def analyze(trader: str) -> dict[str, Any]:
    runs = [
        {"ticker": "AAPL", "date": date, "decision": label, "trader": trader}
        for date, label in zip(DATES, ("BUY", "HOLD", "BUY"))
    ]
    scores = [
        {"ticker": "AAPL", "date": date, "execution_close": 100.0, "exit_close": close}
        for date, close in zip(DATES, (104.0, 99.0, 98.0))
    ]
    with TemporaryDirectory() as folder:
        scoring = Path(folder) / "scoring.json"
        scoring.write_text(json.dumps(scores), encoding="utf-8")
        return performance(runs, scoring, 10.0)


class AnalyzeRunsTests(unittest.TestCase):
    def test_a_label_below_its_heading_is_read(self) -> None:
        filler = "Evidence. " * 80
        for text, expected in (
            (f"{filler}\n### Final Execution Decision\n\n**BUY** - approved", "BUY"),
            (f"{filler}\n### Final Decision\nWe would not BUY here.", "UNPARSED"),
            (f"{filler}\nRecommendation: HOLD\n### Decision\nBUY", "HOLD"),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(decision(text), expected)

    def test_a0_runs_are_scored_without_a_trader_portfolio(self) -> None:
        result = analyze("MISSING")
        self.assertNotIn("trader_long_short", result["pooled"])
        self.assertIn("harness_long_short", result["pooled"])
        self.assertEqual(
            result["by_decision"]["SELL"], {"n": 0, "mean": None, "t": None}
        )
        self.assertIsNone(result["by_decision"]["HOLD"]["t"])

    def test_a1_runs_keep_the_trader_portfolio(self) -> None:
        self.assertIn("trader_long_short", analyze("BUY")["pooled"])


if __name__ == "__main__":
    unittest.main()
