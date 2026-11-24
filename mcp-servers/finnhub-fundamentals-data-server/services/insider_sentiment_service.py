from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import finnhub

from runtime.providers.capture import read_slice, slice_finished, write_slice
from runtime.providers.timecut import (
    NEW_YORK,
    Record,
    admit,
    clamp_date,
    parse_instant,
    public_at_from_date,
)

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

SOURCE = "insider_sentiment"
HISTORY_DAYS = 124


def fetch(request: dict[str, Any], output: Path) -> None:
    """One request from four months before the first candidate to the last."""
    if slice_finished(output, SOURCE):
        return
    client = finnhub.Client(api_key=os.environ["FINNHUB_API_KEY"])
    days = [date.fromisoformat(item["date"]) for item in request["candidates"]]
    start = (min(days) - timedelta(days=HISTORY_DAYS)).isoformat()
    response = client.stock_insider_sentiment(
        request["ticker"], start, max(days).isoformat()
    )
    write_slice(output, SOURCE, response.get("data") or [])


def third_weekday(year: int, month: int) -> date:
    day = date(year, month, 1)
    weekdays = 0
    while True:
        weekdays += day.weekday() < 5
        if weekdays == 3:
            return day
        day += timedelta(days=1)


def _records(raw: Path) -> tuple[list[Record], int]:
    records = []
    dropped = 0
    for row in read_slice(raw, SOURCE):
        year, month = row.get("year"), row.get("month")
        if not year or not month:
            dropped += 1
            continue
        following = date(year + month // 12, month % 12 + 1, 1)
        public_at = public_at_from_date(third_weekday(following.year, following.month))
        records.append(Record(f"{year:04d}-{month:02d}", public_at, SOURCE, row))
    return records, dropped


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    return _records(raw)[0]


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    """A reachable response meets the rule; an empty month is not a gap."""
    records, dropped = _records(raw)
    entries = {}
    for item in request["candidates"]:
        cutoff = parse_instant(item["cutoff"])
        admitted = sorted(r.id for r in records if r.public_at <= cutoff)
        entries[item["date"]] = {
            "reachable": True,
            "records": len(admitted),
            "truncated": False,
            "earliest_reached": admitted[0] if admitted else None,
            "latest_reached": admitted[-1] if admitted else None,
            "required_start": None,
            "coverage_rule_met": True,
            "dropped_rows": dropped,
        }
    return entries


TOOL = "get_insider_sentiment"
RECENT_MONTHS = 3


def serve(copy: FrozenCopy, ticker: str, curr_date: str) -> str:
    """The latest admitted month with a row, at most three months before curr_date."""
    arguments = {"ticker": ticker, "curr_date": curr_date}
    if not copy.owns(ticker):
        return copy.miss(TOOL, arguments, "other_ticker")
    day, notes = clamp_date(date.fromisoformat(curr_date), copy.binding.cutoff)
    index = day.year * 12 + day.month - 1 - RECENT_MONTHS
    first = f"{index // 12:04d}-{index % 12 + 1:02d}"
    months = [
        record
        for record in copy.records(SOURCE)
        if admit(record.public_at, copy.binding.cutoff)
        and record.public_at.astimezone(NEW_YORK).date() <= day
        and record.id >= first
    ]
    if not months:
        return copy.miss(TOOL, arguments, "no_records", notes)
    entry = max(months, key=lambda record: record.id).payload
    return "\n".join(
        [
            *notes,
            f"## {copy.binding.ticker} insider sentiment for {entry['year']}-{entry['month']:02d}:",
            f"Change: {entry['change']}",
            f"Monthly Share Purchase Ratio: {entry['mspr']}",
            "",
            "The change field refers to the net buying/selling from all insiders' transactions. The mspr field refers to monthly share purchase ratio.",
        ]
    )
