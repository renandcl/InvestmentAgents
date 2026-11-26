from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yfinance as yf

from runtime.providers.capture import read_slice, slice_finished, write_slice
from runtime.providers.timecut import (
    NEW_YORK,
    Record,
    admit,
    clamp,
    public_at_from_date,
)

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

TOOL = "get_yfin_market_data"
HISTORY_SLICE = "history"
PRICE_COLUMNS = ("Open", "High", "Low", "Close", "Volume")
LOOKBACK_YEARS = 2


def fetch(request: dict[str, Any], output: Path) -> None:
    """Store the full unrounded adjusted daily history once."""
    if slice_finished(output, HISTORY_SLICE):
        return
    cache = output / ".yfinance"
    cache.mkdir(parents=True, exist_ok=True)
    yf.set_tz_cache_location(str(cache))
    history = yf.Ticker(request["ticker"]).history(period="max", auto_adjust=True)
    bars = [
        {"Date": index.date().isoformat(), **{c: float(row[c]) for c in PRICE_COLUMNS}}
        for index, row in history.iterrows()
    ]
    if not bars:
        raise ValueError(f"No price history returned for {request['ticker']}")
    write_slice(output, HISTORY_SLICE, bars)


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    records = []
    for bar in read_slice(raw, HISTORY_SLICE):
        payload = {column: bar[column] for column in PRICE_COLUMNS}
        public_at = public_at_from_date(date.fromisoformat(bar["Date"]))
        records.append(Record(bar["Date"], public_at, "prices", payload))
    return records


def weekly(bars: list[Record]) -> list[tuple[str, dict[str, float]]]:
    """Aggregate sorted daily bars into Monday-to-Friday weeks labeled by their last day."""
    weeks: dict[tuple[int, int], list[Record]] = {}
    for bar in bars:
        weeks.setdefault(date.fromisoformat(bar.id).isocalendar()[:2], []).append(bar)
    return [
        (
            days[-1].id,
            {
                "Open": days[0].payload["Open"],
                "High": max(day.payload["High"] for day in days),
                "Low": min(day.payload["Low"] for day in days),
                "Close": days[-1].payload["Close"],
                "Volume": sum(day.payload["Volume"] for day in days),
            },
        )
        for days in weeks.values()
    ]


def lookback_days(cutoff: datetime) -> int:
    """Days back to the same calendar date two years before the cutoff."""
    day = cutoff.astimezone(NEW_YORK).date()
    try:
        earlier = day.replace(year=day.year - LOOKBACK_YEARS)
    except ValueError:
        earlier = day.replace(year=day.year - LOOKBACK_YEARS, day=28)
    return (day - earlier).days


def serve(copy: FrozenCopy, symbol: str, start_date: str, end_date: str) -> str:
    """Return the copy's weekly bars for inclusive New York dates, rounded to cents."""
    arguments = {"symbol": symbol, "start_date": start_date, "end_date": end_date}
    if not copy.owns(symbol):
        return copy.miss(TOOL, arguments, "other_ticker")
    window = clamp(
        date.fromisoformat(start_date),
        date.fromisoformat(end_date),
        copy.binding.cutoff,
        lookback_days(copy.binding.cutoff),
    )
    if window.miss_reason in ("invalid_window", "after_cutoff"):
        return copy.miss(TOOL, arguments, window.miss_reason)
    if window.miss_reason:
        copy.miss(TOOL, arguments, window.miss_reason)
    bars = sorted(
        (
            record
            for record in copy.records("prices")
            if window.start <= date.fromisoformat(record.id) <= window.end
            and admit(record.public_at, window.window_end)
        ),
        key=lambda record: record.id,
    )
    if not bars:
        return copy.miss(TOOL, arguments, "no_records", window.notes)
    ticker = copy.binding.ticker
    lines = [
        *window.notes,
        f"## Weekly YFinance OHLCV for {ticker} from {window.start} to {window.end}\n",
        "| Week ending | " + " | ".join(PRICE_COLUMNS) + " |",
        "|" + " --- |" * (len(PRICE_COLUMNS) + 1),
    ]
    for label, bar in weekly(bars):
        values = [
            str(round(bar[c], 2) if c != "Volume" else int(bar[c]))
            for c in PRICE_COLUMNS
        ]
        lines.append(f"| {label} | " + " | ".join(values) + " |")
    return "\n".join(lines) + "\n"
