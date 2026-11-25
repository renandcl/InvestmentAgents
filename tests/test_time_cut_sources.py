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


def insider_records():
    return {
        "insider_transactions": [
            record(
                "insider_transactions",
                f"t{i}",
                filed,
                {"filingDate": filed, "name": name},
            )
            for i, (filed, name) in enumerate(
                (
                    ("2025-12-01", "outside window"),
                    ("2025-12-09", "day 31"),
                    ("2025-12-10", "first day"),
                    (LAST, "kept"),
                    (DAY, LATE),
                )
            )
        ],
        "insider_sentiment": [
            record(
                "insider_sentiment",
                month,
                public,
                {
                    "year": int(month[:4]),
                    "month": int(month[5:]),
                    "change": 1,
                    "mspr": mspr,
                },
            )
            for month, public, mspr in (
                ("2025-11", "2025-12-03", "older"),
                ("2025-12", "2026-01-06", "kept"),
                ("2026-01", DAY, LATE),
            )
        ],
    }


CUTOFF = "2026-01-09T05:00:00Z"
AFTER = "2026-01-09T05:00:01Z"
COVERAGE = {
    "reddit_posts": {
        "subreddits": {
            name: {"reached": True, "truncated": False} for name in SUBREDDITS
        }
    }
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
    finnhub = [
        stamped("finnhub_news", name, instant, {"headline": name, "url": name})
        for name, instant in (
            ("outside lookback", "2025-12-20T15:00:00Z"),
            ("kept headline", "2026-01-06T15:00:00Z"),
            ("next-day midnight", "2026-01-07T05:00:00Z"),
            ("at-cutoff headline", CUTOFF),
            (LATE, AFTER),
        )
    ]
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
            ("p1", "kept post", "2026-01-07T15:00:00Z"),
            ("p2", "at-cutoff post", CUTOFF),
            ("p3", LATE, AFTER),
        )
    ]
    return {"finnhub_news": finnhub, "gdelt_news": gdelt, "reddit_posts": reddit}


class TimeCutSourceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        sources = {"prices": price_records(), **insider_records(), **news_records()}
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
            patch("finnhub.Client"),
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
        insiders = load_service("finnhub-fundamentals-data-server")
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
        news = load_service("finnhub-news-data-server").serve
        gdelt = load_service("gdelt-news-data-server").serve
        reddit = load_service("reddit-news-data-server").serve
        rows = statement_rows + [
            (
                "finnhub news later",
                news,
                ("AAPL", "2026-01-05", "2030-01-01"),
                None,
                "at-cutoff headline",
            ),
            (
                "finnhub news other ticker",
                news,
                ("MSFT", "2026-01-05", LAST),
                "other_ticker",
                None,
            ),
            (
                "finnhub news after cutoff",
                news,
                ("AAPL", DAY, "2030-01-01"),
                "after_cutoff",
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
                "transactions on D",
                insiders.serve_transactions,
                ("AAPL", DAY),
                None,
                "Insider: kept",
            ),
            (
                "transactions other ticker",
                insiders.serve_transactions,
                ("MSFT", DAY),
                "other_ticker",
                None,
            ),
            (
                "transactions no records",
                insiders.serve_transactions,
                ("AAPL", "2025-06-01"),
                "no_records",
                None,
            ),
            (
                "sentiment on D",
                insiders.serve_sentiment,
                ("AAPL", DAY),
                None,
                "Ratio: kept",
            ),
            (
                "sentiment later",
                insiders.serve_sentiment,
                ("AAPL", "2030-01-01"),
                None,
                "Ratio: kept",
            ),
            (
                "sentiment other ticker",
                insiders.serve_sentiment,
                ("MSFT", DAY),
                "other_ticker",
                None,
            ),
            (
                "sentiment no records",
                insiders.serve_sentiment,
                ("AAPL", "2025-06-01"),
                "no_records",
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
            ("finnhub-news-data-server", ("AAPL", "2025-12-01", LAST)),
            ("gdelt-news-data-server", ("Apple earnings", "2025-12-01", LAST)),
            ("reddit-news-data-server", ("AAPL", "2025-12-01", LAST)),
        ):
            with self.subTest(server):
                text = load_service(server).serve(self.copy, *arguments)
                self.assertTrue(text.startswith(note), text[:80])
                self.assertNotIn("outside lookback", text)
                self.assertEqual(self.misses()[-1], "before_lookback")

    def test_earlier_end_dates_exclude_the_next_midnight(self):
        news = load_service("finnhub-news-data-server").serve
        text = news(self.copy, "AAPL", "2026-01-05", "2026-01-06")
        self.assertIn("kept headline", text)
        self.assertNotIn("next-day midnight", text)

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

    def test_insider_window_is_30_filing_dates_and_empty_replies_keep_notes(self):
        insiders = load_service("finnhub-fundamentals-data-server")
        text = insiders.serve_transactions(self.copy, "AAPL", DAY)
        self.assertIn("filed from 2025-12-10 to 2026-01-08", text)
        self.assertIn("Insider: first day", text)
        self.assertNotIn("Insider: day 31", text)
        earlier = insiders.serve_transactions(self.copy, "AAPL", "2026-01-01")
        self.assertTrue(earlier.startswith(LOOKBACK_NOTE.format(day="2025-12-10")))
        self.assertEqual(self.misses()[-1], "before_lookback")
        edgar = load_service("edgar-fundamentals-data-server").serve
        empty = edgar(
            self.copy,
            "get_edgar_income_statement",
            "edgar_income",
            "AAPL",
            "annual",
            DAY,
        )
        self.assertEqual(
            empty, CLAMP_NOTE.format(day=LAST) + "\nNo data available (no_records)."
        )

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
