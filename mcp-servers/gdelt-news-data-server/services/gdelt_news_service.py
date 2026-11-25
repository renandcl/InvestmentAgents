"""GDELT DOC 2.0 article search for the news tool and study dataset (spec 006)."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from runtime.providers.capture import slice_finished, write_slice
from runtime.providers.timecut import (
    NEW_YORK,
    Record,
    clamp,
    format_instant,
    parse_instant,
)
from runtime.providers.universe import STUDY_COMPANIES

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

SOURCE = "gdelt_news"
API_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
LOOKBACK_DAYS = 7
MAX_RECORDS = 250
PAUSE_SECONDS = 6
TIMEOUT_SECONDS = 60
RETRY_WAITS = (30, 60)
COOLDOWN = timedelta(minutes=30)
THROTTLE_MARKER = "throttled-until"
TOOL_MAX_RESULTS = 50
EXTRA_NAMES = {"GOOGL": ("Google",)}
TICKER_QUERIES = {
    ticker: "("
    + " OR ".join(f'"{n}"' for n in (name, *EXTRA_NAMES.get(ticker, ())))
    + f" OR {ticker})"
    for ticker, name in STUDY_COMPANIES.items()
}
MACRO_QUERY = (
    '("Federal Reserve" OR inflation OR "interest rates" OR recession OR tariffs'
    ' OR "stock market")'
)
SEEN_FORMAT = "%Y%m%dT%H%M%SZ"
QUERY_FORMAT = "%Y%m%d%H%M%S"


def _pools(request: dict[str, Any], raw: Path) -> dict[str, tuple[str, Path]]:
    """Ticker pools live per ticker; the macro pool is shared by every ticker."""
    return {
        "ticker": (TICKER_QUERIES[request["ticker"]], raw),
        "macro": (MACRO_QUERY, raw.parent / "macro"),
    }


class Throttled(Exception):
    """GDELT refused a request; retrying while blocked only extends the block."""


def search(
    query: str,
    start: datetime,
    end: datetime,
    pause: int = PAUSE_SECONDS,
    waits: tuple[int, ...] = RETRY_WAITS,
) -> list[dict[str, Any]] | None:
    """Articles GDELT first saw between start and end; None after exhausted retries.

    GDELT allows one request every 5 seconds and answers throttled requests with 429
    or an empty 200 body; both raise Throttled instead of retrying.
    """
    params = {
        "query": f"{query} sourcelang:english",
        "mode": "artlist",
        "format": "json",
        "maxrecords": MAX_RECORDS,
        "sort": "hybridrel",
        "startdatetime": start.astimezone(timezone.utc).strftime(QUERY_FORMAT),
        "enddatetime": end.astimezone(timezone.utc).strftime(QUERY_FORMAT),
    }
    request = Request(f"{API_URL}?{urlencode(params)}")
    for wait in (*waits, None):
        time.sleep(pause)
        try:
            with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                body = json.loads(response.read() or b"{}")
        except (OSError, HTTPException, ValueError) as error:
            if isinstance(error, HTTPError) and error.code == 429:
                raise Throttled from None
            if wait is None:
                return None
            time.sleep(wait)
            continue
        if "articles" not in body:
            raise Throttled
        return body["articles"]
    return None


def fetch(request: dict[str, Any], output: Path) -> None:
    """An unreachable window is left unfinished, so a resumed capture retries it.

    A throttled reply stops every GDELT request of the capture for COOLDOWN.
    """
    marker = output.parent / THROTTLE_MARKER
    now = datetime.now(timezone.utc)
    if marker.exists() and parse_instant(marker.read_text("utf-8")) > now:
        return
    for item in request["candidates"]:
        cutoff = parse_instant(item["cutoff"])
        for pool, (query, folder) in _pools(request, output).items():
            name = f"{pool}-{item['date']}"
            if slice_finished(folder, name):
                continue
            try:
                articles = search(query, cutoff - timedelta(days=LOOKBACK_DAYS), cutoff)
            except Throttled:
                marker.parent.mkdir(parents=True, exist_ok=True)
                until = datetime.now(timezone.utc) + COOLDOWN
                pending = marker.with_suffix(".pending")
                pending.write_text(format_instant(until), "utf-8")
                pending.replace(marker)
                return
            if articles is not None:
                write_slice(folder, name, articles)


def _window(
    request: dict[str, Any], raw: Path, item: dict[str, str]
) -> tuple[list[Record], dict[str, Any]]:
    cutoff = parse_instant(item["cutoff"])
    records: dict[str, Record] = {}
    reachable = True
    truncated = False
    dropped = 0
    for pool, (_, folder) in _pools(request, raw).items():
        path = folder / f"{pool}-{item['date']}.json"
        if not slice_finished(folder, f"{pool}-{item['date']}"):
            reachable = False
            continue
        articles = json.loads(path.read_text(encoding="utf-8"))
        truncated = truncated or len(articles) >= MAX_RECORDS
        for article in articles:
            try:
                seen = datetime.strptime(article.get("seendate", ""), SEEN_FORMAT)
            except ValueError:
                dropped += 1
                continue
            seen = seen.replace(tzinfo=timezone.utc)
            url = article.get("url")
            if not url or seen > cutoff or url in records:
                continue
            payload = {
                "title": article.get("title", ""),
                "domain": article.get("domain", ""),
                "url": url,
                "seendate": article["seendate"],
                "pool": pool,
                "window": item["date"],
            }
            records[url] = Record(f"{item['date']}|{url}", seen, SOURCE, payload)
    days = Counter(
        record.public_at.astimezone(NEW_YORK).date().isoformat()
        for record in records.values()
    )
    entry = {
        "reachable": reachable,
        "records": len(records),
        "truncated": truncated,
        "earliest_reached": min(days, default=None),
        "latest_reached": max(days, default=None),
        "required_start": (cutoff.astimezone(NEW_YORK) - timedelta(days=LOOKBACK_DAYS))
        .date()
        .isoformat(),
        "coverage_rule_met": True,
        "per_day_articles": dict(sorted(days.items())),
        "dropped_rows": dropped,
    }
    return list(records.values()), entry


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    return [
        record
        for item in request["candidates"]
        for record in _window(request, raw, item)[0]
    ]


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    """News is optional: truncated and unreachable windows still meet the rule."""
    return {
        item["date"]: {SOURCE: _window(request, raw, item)[1]}
        for item in request["candidates"]
    }


TOOL = "get_gdelt_news"
TOKEN = re.compile(r"[a-z0-9]+(?:[&.'-][a-z0-9]+)*")
STOP_WORDS = frozenset(
    "a an and are as at be by for from in is it of on or that the to was were will with".split()
)


def terms(text: str) -> set[str]:
    return set(TOKEN.findall(text.lower())) - STOP_WORDS


def serve(copy: FrozenCopy, query: str, start_date: str, end_date: str) -> str:
    """Rank the copy's articles by search-word overlap, then newest, at most 50."""
    arguments = {"query": query, "start_date": start_date, "end_date": end_date}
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
    notes = list(window.notes)
    if not copy.coverage()[SOURCE]["reachable"]:
        copy.miss(TOOL, arguments, "news_unreachable")
        notes.append("Note: part of the GDELT news before this date was not captured.")
    words = terms(query)
    if not words:
        return copy.miss(TOOL, arguments, "no_usable_terms", notes)
    bonus = int(bool(words & terms(TICKER_QUERIES.get(copy.binding.ticker, ""))))
    scored = []
    for record in copy.window(SOURCE, window):
        score = len(words & terms(record.payload["title"]))
        score += bonus if record.payload["pool"] == "ticker" else 0
        if score:
            scored.append((score, record))
    if not scored:
        return copy.miss(TOOL, arguments, "no_term_overlap", notes)
    scored.sort(key=lambda item: item[1].id)
    scored.sort(key=lambda item: (item[0], item[1].public_at), reverse=True)
    entries = [
        f"### {record.payload['title']}\n"
        f"Source: {record.payload['domain']} | Date: {record.payload['seendate']}\n"
        f"URL: {record.payload['url']}\n"
        for _, record in scored[:TOOL_MAX_RESULTS]
    ]
    heading = f"## {query} GDELT News, from {window.start} to {window.end}:"
    return "\n".join([*notes, heading, *entries])
