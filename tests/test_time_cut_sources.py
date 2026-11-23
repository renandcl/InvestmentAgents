"""Offline acceptance: every tool serves only its frozen copy (spec 006 AT-02/03/05)."""

import importlib.util
import json
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd
from isolation_helpers import write_dataset
from stockstats import wrap

from runtime.core.context import REPO_ROOT, RunConfig
from runtime.providers.dataset import FrozenCopy, resolve_copy
from runtime.providers.timecut import CLAMP_NOTE, format_instant, public_at_from_date

DAY = "2026-01-09"
LAST = "2026-01-08"


def load_service(server):
    directory = REPO_ROOT / "mcp-servers" / server / "services"
    name = f"{server.replace('-', '_')}_services"
    spec = importlib.util.spec_from_file_location(
        name, directory / "__init__.py", submodule_search_locations=[str(directory)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def price_records():
    """Weekday bars through D, so D's own bar lies after the cutoff."""
    records, day = [], date(2025, 10, 1)
    while day <= date.fromisoformat(DAY):
        if day.weekday() < 5:
            close = 100 + len(records) + 0.12345
            records.append(
                {
                    "id": day.isoformat(),
                    "public_at": format_instant(public_at_from_date(day)),
                    "source": "prices",
                    "payload": {
                        "Open": close,
                        "High": close + 1,
                        "Low": close - 1,
                        "Close": close,
                        "Volume": 1000 + len(records),
                    },
                }
            )
        day += timedelta(days=1)
    return records


class TimeCutSourceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        files = [("prices.json", {"source": "prices", "records": price_records()})]
        digest = write_dataset(root / "datasets", "study", [("AAPL", DAY)], files)
        config = RunConfig(
            "AAPL",
            DAY,
            output_root=root / "runs",
            dataset_id="study",
            dataset_hash=digest,
            dataset_root=root / "datasets",
        )
        self.cache = root / "cache"
        self.cache.mkdir()
        self.copy = FrozenCopy.open(resolve_copy(config), self.cache)
        vendors = [patch("yfinance.Ticker"), patch("yfinance.download")]
        for vendor in vendors:
            vendor.start().side_effect = AssertionError("vendor call")
            self.addCleanup(vendor.stop)

    def misses(self):
        path = self.cache / "misses.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return [json.loads(line)["reason"] for line in lines]

    def test_tools_serve_only_admitted_records(self):
        market = load_service("yfin-market-data-server").serve
        indicators = load_service("stockstats-market-data-server").serve
        note = CLAMP_NOTE.format(day=LAST)
        rows = [
            ("market later end", market, ("AAPL", "2026-01-01", "2030-01-01"), None),
            (
                "market other ticker",
                market,
                ("MSFT", "2026-01-01", LAST),
                "other_ticker",
            ),
            (
                "market after cutoff",
                market,
                ("$aapl", DAY, "2030-01-01"),
                "after_cutoff",
            ),
            (
                "market no records",
                market,
                ("AAPL", "2025-01-01", "2025-01-05"),
                "no_records",
            ),
            ("indicator on D", indicators, ("AAPL", "close_10_ema", DAY, 5), None),
            ("indicator later", indicators, ("AAPL", "rsi", "2030-01-01", 5), None),
            (
                "indicator weekend only",
                indicators,
                ("AAPL", "rsi", "2026-01-04", 1),
                "no_records",
            ),
            (
                "indicator other ticker",
                indicators,
                ("MSFT", "rsi", LAST, 5),
                "other_ticker",
            ),
        ]
        for name, serve, arguments, reason in rows:
            with self.subTest(name):
                before = self.misses()
                text = serve(self.copy, *arguments)
                self.assertNotIn(DAY + " |", text)
                self.assertNotIn(DAY + ":", text)
                if reason:
                    self.assertEqual(text, f"No data available ({reason}).")
                    self.assertEqual(self.misses(), [*before, reason])
                    continue
                self.assertTrue(text.startswith(note), text[:80])
                self.assertIn(LAST, text)
                self.assertEqual(self.misses(), before)

    def test_market_table_rounds_and_indicators_use_unrounded_bars(self):
        market = load_service("yfin-market-data-server").serve
        indicators = load_service("stockstats-market-data-server").serve
        bars = [r for r in price_records() if r["id"] <= LAST]
        close = round(bars[-1]["payload"]["Close"], 2)
        self.assertIn(f"| {LAST} | {close} |", market(self.copy, "AAPL", LAST, LAST))
        frame = pd.DataFrame(
            [
                {"date": r["id"], **{k.lower(): v for k, v in r["payload"].items()}}
                for r in bars
            ]
        )
        expected = wrap(frame)["close_10_ema"].to_dict()[LAST]
        text = indicators(self.copy, "AAPL", "close_10_ema", LAST, 1)
        self.assertIn(f"{LAST}: {expected}", text)


if __name__ == "__main__":
    unittest.main()
