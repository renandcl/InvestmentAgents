from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import finnhub

from runtime.providers.capture import fetch_windows, read_windows, window_coverage
from runtime.providers.timecut import (
    NEW_YORK,
    Record,
    clamp,
    last_admitted_date,
    parse_instant,
)

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

SOURCE = "finnhub_news"
LOOKBACK_DAYS = 7
NEWS_PAGE_MAX: int | None = None


def fetch(request: dict[str, Any], output: Path) -> None:
    client = finnhub.Client(api_key=os.environ["FINNHUB_API_KEY"])
    cutoffs = [parse_instant(item["cutoff"]) for item in request["candidates"]]
    first = (min(cutoffs).astimezone(NEW_YORK) - timedelta(days=LOOKBACK_DAYS)).date()

    def window(start: date, end: date) -> list[dict[str, Any]]:
        articles = client.company_news(
            request["ticker"], _from=start.isoformat(), to=end.isoformat()
        )
        return articles or []

    fetch_windows(
        output,
        SOURCE,
        first,
        last_admitted_date(max(cutoffs)),
        window,
        NEWS_PAGE_MAX,
    )


def _records(raw: Path) -> tuple[list[Record], int]:
    records = []
    dropped = 0
    for window in read_windows(raw, SOURCE):
        for article in window["rows"]:
            stamp = article.get("datetime")
            if not isinstance(stamp, int) or stamp <= 0:
                dropped += 1
                continue
            public_at = datetime.fromtimestamp(stamp, tz=timezone.utc)
            identifier = str(article.get("id") or article.get("url"))
            records.append(Record(identifier, public_at, SOURCE, article))
    return records, dropped


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    return _records(raw)[0]


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    records, dropped = _records(raw)
    windows = read_windows(raw, SOURCE)
    return {
        item["date"]: {
            SOURCE: window_coverage(
                records, windows, item, LOOKBACK_DAYS, NEWS_PAGE_MAX, dropped
            )
        }
        for item in request["candidates"]
    }


TOOL = "get_finnhub_news"
RECORD_CAP = 50


def serve(copy: FrozenCopy, ticker: str, start_date: str, end_date: str) -> str:
    """Company news first published from start_date through end_date, newest first."""
    arguments = {"ticker": ticker, "start_date": start_date, "end_date": end_date}
    if not copy.owns(ticker):
        return copy.miss(TOOL, arguments, "other_ticker")
    window = clamp(
        date.fromisoformat(start_date),
        date.fromisoformat(end_date),
        copy.binding.cutoff,
        LOOKBACK_DAYS,
    )
    if window.miss_reason in ("invalid_window", "after_cutoff"):
        return copy.miss(TOOL, arguments, window.miss_reason)
    if window.miss_reason:
        copy.miss(TOOL, arguments, window.miss_reason)
    articles = copy.window(SOURCE, window)[:RECORD_CAP]
    if not articles:
        return copy.miss(TOOL, arguments, "no_records", window.notes)
    entries = [
        f"### {entry.get('headline', '')} ({record.public_at:%Y-%m-%d %H:%M} UTC)\n"
        f"Source: {entry.get('source', '')}\n{entry.get('summary', '')}\n"
        f"URL: {entry.get('url', '')}\n"
        for record, entry in ((r, r.payload) for r in articles)
    ]
    heading = f"## {copy.binding.ticker} News, from {window.start} to {window.end}:"
    return "\n".join([*window.notes, heading, *entries])
