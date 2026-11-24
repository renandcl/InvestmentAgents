from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import finnhub

from runtime.providers.capture import fetch_windows, read_windows, window_coverage
from runtime.providers.timecut import (
    NEW_YORK,
    Record,
    admit,
    clamp,
    clamp_date,
    last_admitted_date,
    parse_instant,
    public_at_from_date,
)

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

SOURCE = "insider_transactions"
LOOKBACK_DAYS = 30
INSIDER_PAGE_MAX: int | None = None
ID_FIELDS = ("id", "name", "transactionDate", "transactionCode", "share")


def fetch(request: dict[str, Any], output: Path) -> None:
    """Start 30 days before the earliest lookback so late filings are reached."""
    client = finnhub.Client(api_key=os.environ["FINNHUB_API_KEY"])
    cutoffs = [parse_instant(item["cutoff"]) for item in request["candidates"]]
    first = (min(cutoffs).astimezone(NEW_YORK) - timedelta(days=LOOKBACK_DAYS)).date()

    def window(start: date, end: date) -> list[dict[str, Any]]:
        response = client.stock_insider_transactions(
            request["ticker"], start.isoformat(), end.isoformat()
        )
        return response.get("data") or []

    fetch_windows(
        output,
        SOURCE,
        first - timedelta(days=LOOKBACK_DAYS),
        last_admitted_date(max(cutoffs)),
        window,
        INSIDER_PAGE_MAX,
    )


def _records(raw: Path) -> tuple[list[Record], int]:
    records = []
    dropped = 0
    for window in read_windows(raw, SOURCE):
        for row in window["rows"]:
            try:
                filed = date.fromisoformat(row.get("filingDate") or "")
            except ValueError:
                dropped += 1
                continue
            fields = [str(row.get(name, "")) for name in ID_FIELDS]
            identifier = "|".join([*fields, str(row.get("transactionPrice", ""))])
            records.append(Record(identifier, public_at_from_date(filed), SOURCE, row))
    return records, dropped


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    return _records(raw)[0]


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    records, dropped = _records(raw)
    windows = read_windows(raw, SOURCE)
    return {
        item["date"]: window_coverage(
            records,
            windows,
            item,
            LOOKBACK_DAYS,
            INSIDER_PAGE_MAX,
            dropped,
            filing_lag_days=LOOKBACK_DAYS,
        )
        for item in request["candidates"]
    }


TOOL = "get_insider_transactions"
RECORD_CAP = 100
EXPLANATION = "The change field reflects the variation in share count—here a negative number indicates a reduction in holdings—while share specifies the total number of shares involved. The transactionPrice denotes the per-share price at which the trade was executed, and transactionDate marks when the transaction occurred. The name field identifies the insider making the trade, and transactionCode (e.g., S for sale) clarifies the nature of the transaction. FilingDate records when the transaction was officially reported, and the unique id links to the specific SEC filing, as indicated by the source. Additionally, the symbol ties the transaction to a particular company, isDerivative flags whether the trade involves derivative securities, and currency notes the currency context of the transaction."


def serve(copy: FrozenCopy, ticker: str, curr_date: str) -> str:
    """Transactions filed on the 30 New York dates ending at curr_date, newest first."""
    arguments = {"ticker": ticker, "curr_date": curr_date}
    if not copy.owns(ticker):
        return copy.miss(TOOL, arguments, "other_ticker")
    day, notes = clamp_date(date.fromisoformat(curr_date), copy.binding.cutoff)
    window = clamp(
        day - timedelta(days=LOOKBACK_DAYS - 1), day, copy.binding.cutoff, LOOKBACK_DAYS
    )
    notes = (*notes, *window.notes)
    if window.miss_reason:
        copy.miss(TOOL, arguments, window.miss_reason)
    start = window.start
    rows = sorted(
        (
            record
            for record in copy.records(SOURCE)
            if admit(record.public_at, copy.binding.cutoff)
            and start.isoformat() <= record.payload["filingDate"] <= day.isoformat()
        ),
        key=lambda record: (record.payload["filingDate"], record.id),
        reverse=True,
    )[:RECORD_CAP]
    if not rows:
        return copy.miss(TOOL, arguments, "no_records", notes)
    entries = [
        f"### Filing Date: {row.get('filingDate', '')}, Insider: {row.get('name', '')}\n"
        f"Change: {row.get('change', '')}\n"
        f"Shares: {row.get('share', '')}\n"
        f"Transaction Price: {row.get('transactionPrice', '')}\n"
        f"Transaction Code: {row.get('transactionCode', '')}\n"
        f"Transaction Date: {row.get('transactionDate', '')}\n"
        f"Symbol: {row.get('symbol', '')}\n"
        f"Is Derivative: {row.get('isDerivative', '')}\n"
        f"Currency: {row.get('currency', '')}\n"
        f"Source: {row.get('source', '')}\n"
        f"SEC Filing ID: {row.get('id', '')}\n"
        for row in (record.payload for record in rows)
    ]
    heading = (
        f"## {copy.binding.ticker} insider transactions filed from {start} to {day}:"
    )
    return "\n".join([*notes, heading, *entries, EXPLANATION])
