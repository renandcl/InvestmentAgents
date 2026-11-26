"""Offline acceptance: every tool serves only its frozen copy (spec 006 AT-02/03/05)."""

import importlib.util
import json
import sys
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd
from isolation_helpers import write_dataset
from stockstats import wrap

from runtime.core.context import REPO_ROOT, RunConfig
from runtime.providers.dataset import FrozenCopy, resolve_copy
from runtime.providers.timecut import (
    CLAMP_NOTE,
    LOOKBACK_NOTE,
    format_instant,
    public_at_from_date,
)

DAY = "2026-01-09"
LAST = "2026-01-08"
LATE = "after-cutoff"
SUBREDDITS = ("stocks", "investing", "ValueInvesting", "Daytrading", "options")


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


def record(source, identifier, public_day, payload):
    public_at = format_instant(public_at_from_date(date.fromisoformat(public_day)))
    return {
        "id": identifier,
        "public_at": public_at,
        "source": source,
        "payload": payload,
    }


def statement_records(source):
    """Quarterly filings: one older, one on the last admitted date, one after."""
    return [
        record(
            source,
            f"quarterly|{report}|{filed}",
            filed,
            {"Report Date": report, "Publish Date": filed, "Value": value},
        )
        for report, filed, value in (
            ("2025-06-28", "2025-08-01", "older"),
            ("2025-09-27", LAST, "kept"),
            ("2025-12-27", DAY, LATE),
        )
    ]


CUTOFF = "2026-01-09T05:00:00Z"
AFTER = "2026-01-09T05:00:01Z"
COVERAGE = {
    "gdelt_news": {"reachable": True},
    "reddit_posts": {
        "subreddits": {
            name: {"reached": True, "truncated": False} for name in SUBREDDITS
        }
    },
}


def stamped(source, identifier, instant, payload):
    return {
        "id": identifier,
        "public_at": instant,
        "source": source,
        "payload": payload,
    }


def news_records():
    """Timestamped records: one inside the window, one exactly at the cutoff, one after."""
    gdelt = [
        stamped(
            "gdelt_news",
            f"{DAY}|{url}",
            instant,
            {
                "title": title,
                "domain": "example.com",
                "url": url,
                "seendate": instant.replace("-", "").replace(":", ""),
                "pool": pool,
                "window": DAY,
            },
        )
        for url, title, pool, instant in (
            ("u1", "Apple earnings beat estimates", "ticker", "2026-01-07T15:00:00Z"),
            ("u2", "Apple supplier at-cutoff headline", "ticker", CUTOFF),
            ("u3", "Inflation cools", "macro", "2026-01-08T15:00:00Z"),
            ("u4", f"Apple {LATE}", "ticker", AFTER),
        )
    ]
    reddit = [
        stamped(
            "reddit_posts",
            post_id,
            instant,
            {
                "id": post_id,
                "title": title,
                "selftext": "opinion",
                "created_utc": 0,
                "subreddit": "stocks",
                "reddit_url": f"https://www.reddit.com/{post_id}",
            },
        )
        for post_id, title, instant in (
            ("p0", "next-day midnight post", "2026-01-07T05:00:00Z"),
            ("p1", "kept post", "2026-01-07T15:00:00Z"),
            ("p2", "at-cutoff post", CUTOFF),
            ("p3", LATE, AFTER),
        )
    ]
    form4 = [
        stamped(
            "form4_transactions",
            f"a{number}|0",
            instant,
            {
                "Accession": f"a{number}",
                "Form": "4",
                "Owner": owner,
                "Title": "CFO",
                "Security": "Common Stock",
                "Derivative": False,
                "Date": "2026-01-05",
                "Code": code,
                "Shares": 100.0,
                "Price": 10.0,
                "Acquired or Disposed": "D",
                "Held After": 900.0,
                "Footnotes": footnotes,
            },
        )
        for number, (owner, code, footnotes, instant) in enumerate(
            (
                ("outside window", "S", [], "2025-12-09T15:00:00Z"),
                ("kept seller", "S", [], "2026-01-06T15:00:00Z"),
                ("kept vesting", "M", [], "2026-01-07T15:00:00Z"),
                ("at-cutoff withholding", "F", ["No shares were sold."], CUTOFF),
                (LATE, "S", [], AFTER),
            )
        )
    ]
    events = [
        stamped(
            "form8k_events",
            name,
            instant,
            {"Accession": name, "Items": ["2.02 Results of Operations"], "Text": text},
        )
        for name, text, instant in (
            ("kept release", "kept release", "2026-01-06T21:00:00Z"),
            ("at-cutoff release", "at-cutoff release " + "x" * 7000, CUTOFF),
            (LATE, LATE, AFTER),
        )
    ]
    return {
        "gdelt_news": gdelt,
        "reddit_posts": reddit,
        "form4_transactions": form4,
        "form8k_events": events,
    }


class TimeCutSourceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        sources = {"prices": price_records(), **news_records()}
        for source in ("edgar_balance", "edgar_cashflow", "edgar_income"):
            sources[source] = statement_records(source)
        files = [
            (f"{source}.json", {"source": source, "records": records})
            for source, records in sources.items()
        ] + [("coverage.json", COVERAGE)]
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
        vendors = [
            patch("yfinance.Ticker"),
            patch("yfinance.download"),
            patch("requests.get"),
        ]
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
        edgar = load_service("edgar-fundamentals-data-server").serve
        note = CLAMP_NOTE.format(day=LAST)
        statement_rows = [
            row
            for tool, source in (
                ("get_edgar_balance_sheet", "edgar_balance"),
                ("get_edgar_cashflow", "edgar_cashflow"),
                ("get_edgar_income_statement", "edgar_income"),
            )
            for row in (
                (
                    f"{tool} on D",
                    edgar,
                    (tool, source, "AAPL", "quarterly", DAY),
                    None,
                    "Value: kept",
                ),
                (
                    f"{tool} later",
                    edgar,
                    (tool, source, "AAPL", "quarterly", "2030-01-01"),
                    None,
                    "Value: kept",
                ),
                (
                    f"{tool} other ticker",
                    edgar,
                    (tool, source, "MSFT", "quarterly", DAY),
                    "other_ticker",
                    None,
                ),
                (
                    f"{tool} no records",
                    edgar,
                    (tool, source, "AAPL", "annual", DAY),
                    "no_records",
                    None,
                ),
            )
        ]
        gdelt = load_service("gdelt-news-data-server").serve
        reddit = load_service("reddit-news-data-server").serve
        transactions = load_service("edgar-fundamentals-data-server").serve_transactions
        events = load_service("edgar-fundamentals-data-server").serve_events
        rows = statement_rows + [
            (
                "8-K later",
                events,
                ("AAPL", "2030-01-01"),
                None,
                "at-cutoff release",
            ),
            (
                "8-K other ticker",
                events,
                ("MSFT", LAST),
                "other_ticker",
                None,
            ),
            (
                "8-K no records",
                events,
                ("AAPL", "2025-06-01"),
                "no_records",
                None,
            ),
            (
                "form4 on D",
                transactions,
                ("AAPL", DAY),
                None,
                "at-cutoff withholding",
            ),
            (
                "form4 other ticker",
                transactions,
                ("MSFT", DAY),
                "other_ticker",
                None,
            ),
            (
                "form4 no records",
                transactions,
                ("AAPL", "2025-06-01"),
                "no_records",
                None,
            ),
            (
                "gdelt later",
                gdelt,
                ("Apple earnings", "2026-01-05", "2030-01-01"),
                None,
                "at-cutoff headline",
            ),
            (
                "gdelt no usable terms",
                gdelt,
                ("the of", "2026-01-05", LAST),
                "no_usable_terms",
                None,
            ),
            (
                "gdelt no term overlap",
                gdelt,
                ("zebra", "2026-01-05", LAST),
                "no_term_overlap",
                None,
            ),
            (
                "gdelt invalid window",
                gdelt,
                ("Apple", LAST, "2026-01-05"),
                "invalid_window",
                None,
            ),
            (
                "reddit later",
                reddit,
                ("AAPL", "2026-01-05", "2030-01-01"),
                None,
                "at-cutoff post",
            ),
            (
                "reddit other ticker",
                reddit,
                ("MSFT", "2026-01-05", LAST),
                "other_ticker",
                None,
            ),
            (
                "market later end",
                market,
                ("AAPL", "2026-01-01", "2030-01-01"),
                None,
                LAST,
            ),
            (
                "market other ticker",
                market,
                ("MSFT", "2026-01-01", LAST),
                "other_ticker",
                None,
            ),
            (
                "market after cutoff",
                market,
                ("$aapl", DAY, "2030-01-01"),
                "after_cutoff",
                None,
            ),
            (
                "market no records",
                market,
                ("AAPL", "2025-01-01", "2025-01-05"),
                "no_records",
                None,
            ),
            (
                "indicator on D",
                indicators,
                ("AAPL", "close_10_ema", DAY, 5),
                None,
                LAST,
            ),
            (
                "indicator later",
                indicators,
                ("AAPL", "rsi", "2030-01-01", 5),
                None,
                LAST,
            ),
            (
                "indicator weekend only",
                indicators,
                ("AAPL", "rsi", "2026-01-04", 1),
                "no_records",
                None,
            ),
            (
                "indicator other ticker",
                indicators,
                ("MSFT", "rsi", LAST, 5),
                "other_ticker",
                None,
            ),
        ]
        for name, serve, arguments, reason, present in rows:
            with self.subTest(name):
                before = self.misses()
                text = serve(self.copy, *arguments)
                self.assertNotIn(LATE, text)
                self.assertNotIn(DAY + " |", text)
                self.assertNotIn(DAY + ":", text)
                if reason:
                    self.assertTrue(text.endswith(f"No data available ({reason})."))
                    self.assertEqual(self.misses()[-1], reason)
                    self.assertGreater(len(self.misses()), len(before))
                    continue
                self.assertTrue(text.startswith(note), text[:80])
                self.assertIn(present, text)
                self.assertEqual(self.misses(), before)

    def test_starts_before_the_lookback_are_noted_and_logged(self):
        note = LOOKBACK_NOTE.format(day="2026-01-02")
        for server, arguments in (
            ("gdelt-news-data-server", ("Apple earnings", "2025-12-01", LAST)),
            ("reddit-news-data-server", ("AAPL", "2025-12-01", LAST)),
        ):
            with self.subTest(server):
                text = load_service(server).serve(self.copy, *arguments)
                self.assertTrue(text.startswith(note), text[:80])
                self.assertNotIn("outside lookback", text)
                self.assertEqual(self.misses()[-1], "before_lookback")

    def test_earlier_end_dates_exclude_the_next_midnight(self):
        reddit = load_service("reddit-news-data-server").serve
        through_7th = reddit(self.copy, "AAPL", "2026-01-05", "2026-01-07")
        self.assertIn("next-day midnight", through_7th)
        through_6th = reddit(self.copy, "AAPL", "2026-01-05", "2026-01-06")
        self.assertNotIn("next-day midnight", through_6th)

    def test_gdelt_ranks_by_term_overlap_and_ticker_pool(self):
        text = load_service("gdelt-news-data-server").serve(
            self.copy, "Apple earnings inflation", "2026-01-05", LAST
        )
        titles = [line for line in text.splitlines() if line.startswith("### ")]
        self.assertEqual(
            titles,
            [
                "### Apple earnings beat estimates",
                "### Apple supplier at-cutoff headline",
                "### Inflation cools",
            ],
        )

    def test_gdelt_notes_and_logs_uncaptured_news(self):
        gdelt = load_service("gdelt-news-data-server").serve
        coverage = {"gdelt_news": {"reachable": False}}
        with patch.object(FrozenCopy, "coverage", return_value=coverage):
            text = gdelt(self.copy, "Apple earnings", "2026-01-05", LAST)
        self.assertIn("not captured", text)
        self.assertIn("### Apple earnings beat estimates", text)
        self.assertEqual(self.misses(), ["news_unreachable"])

    def test_form4_explains_codes_and_numbers_footnotes(self):
        edgar = load_service("edgar-fundamentals-data-server")
        text = edgar.serve_transactions(self.copy, "AAPL", LAST)
        self.assertIn("F (shares withheld for tax or exercise price, not a sale)", text)
        self.assertIn("S (open-market or private sale)", text)
        self.assertIn("M (RSU vesting or option exercise, not a purchase)", text)
        self.assertIn("[1] No shares were sold.", text)
        self.assertIn("kept seller", text)
        self.assertNotIn("outside window", text)
        older = replace(self.copy, files=frozenset())
        text = edgar.serve_transactions(older, "AAPL", LAST)
        self.assertEqual(text, "No data available (source_missing).")
        text = edgar.serve_events(older, "AAPL", LAST)
        self.assertEqual(text, "No data available (source_missing).")

    def test_8k_text_is_cut_with_a_note_and_item_titles(self):
        edgar = load_service("edgar-fundamentals-data-server")
        text = edgar.serve_events(self.copy, "AAPL", LAST)
        self.assertIn("Items: 2.02 Results of Operations", text)
        self.assertIn("Note: text cut at 6,000 of 7,018 characters.", text)
        self.assertIn("kept release", text)

    def test_market_table_is_weekly_and_indicators_use_unrounded_bars(self):
        market = load_service("yfin-market-data-server").serve
        indicators = load_service("stockstats-market-data-server").serve
        bars = [r for r in price_records() if r["id"] <= LAST]
        week = [r["payload"] for r in bars if r["id"] >= "2026-01-05"]
        row = (
            f"| {LAST} | {round(week[0]['Open'], 2)} | {round(week[-1]['High'], 2)} "
            f"| {round(week[0]['Low'], 2)} | {round(week[-1]['Close'], 2)} "
            f"| {sum(day['Volume'] for day in week)} |"
        )
        lines = market(self.copy, "AAPL", "2025-12-29", "2030-01-01").splitlines()
        self.assertEqual(lines[-1], row)
        self.assertTrue(lines[-2].startswith("| 2026-01-02 |"))
        two_years = market(self.copy, "AAPL", "2024-01-09", LAST)
        self.assertNotIn(LOOKBACK_NOTE.format(day="2024-01-09"), two_years)
        self.assertEqual(self.misses(), [])
        self.assertEqual(
            market(self.copy, "AAPL", "2024-01-08", LAST).splitlines()[0],
            LOOKBACK_NOTE.format(day="2024-01-09"),
        )
        self.assertEqual(self.misses(), ["before_lookback"])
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
