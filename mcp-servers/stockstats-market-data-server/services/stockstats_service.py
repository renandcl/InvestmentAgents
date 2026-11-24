from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

import pandas as pd
from stockstats import wrap

from runtime.providers.timecut import admit, clamp_date

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

TOOL = "get_stockstats_indicators_report"
NOT_TRADING = "N/A: Not a trading day (weekend or holiday)"
DESCRIPTIONS = {
    "close_50_sma": "50 SMA: A medium-term trend indicator. Usage: Identify trend direction and serve as dynamic support/resistance. Tips: It lags price; combine with faster indicators for timely signals.",
    "close_200_sma": "200 SMA: A long-term trend benchmark. Usage: Confirm overall market trend and identify golden/death cross setups. Tips: It reacts slowly; best for strategic trend confirmation rather than frequent trading entries.",
    "close_10_ema": "10 EMA: A responsive short-term average. Usage: Capture quick shifts in momentum and potential entry points. Tips: Prone to noise in choppy markets; use alongside longer averages for filtering false signals.",
    "macd": "MACD: Computes momentum via differences of EMAs. Usage: Look for crossovers and divergence as signals of trend changes. Tips: Confirm with other indicators in low-volatility or sideways markets.",
    "macds": "MACD Signal: EMA smoothing of the MACD line. Usage: Crossovers with MACD line to trigger trades. Tips: Use within broader strategy.",
    "macdh": "MACD Histogram: Gap between MACD line and signal; visualize momentum strength, spot divergence early.",
    "rsi": "RSI: Momentum overbought/oversold (70/30). Divergences can flag reversals; can stay extreme in strong trends.",
    "boll": "Bollinger Middle (20 SMA) base for bands; dynamic benchmark for price movement.",
    "boll_ub": "Bollinger Upper Band (2σ above middle). Potential overbought / breakout zone; price can ride band in trends.",
    "boll_lb": "Bollinger Lower Band (2σ below middle). Potential oversold / reversal zone; confirm with other signals.",
    "atr": "ATR: Average True Range volatility measure. Use for stop placement / position sizing.",
    "vwma": "VWMA: Volume-weighted moving average; confirms trends integrating price + volume.",
    "mfi": "MFI: Money Flow Index (price * volume). Overbought >80 / oversold <20; divergences flag potential reversals.",
}


def serve(
    copy: FrozenCopy,
    symbol: str,
    indicator: str,
    curr_date: str,
    look_back_days: int = 30,
) -> str:
    """Compute an indicator window from the copy's unrounded daily bars."""
    if indicator not in DESCRIPTIONS:
        raise ValueError(
            f"Indicator {indicator} is not supported. Choose from: {', '.join(DESCRIPTIONS)}"
        )
    arguments = {
        "symbol": symbol,
        "indicator": indicator,
        "curr_date": curr_date,
        "look_back_days": look_back_days,
    }
    if not copy.owns(symbol):
        return copy.miss(TOOL, arguments, "other_ticker")
    day, notes = clamp_date(date.fromisoformat(curr_date), copy.binding.cutoff)
    bars = sorted(
        (
            record
            for record in copy.records("prices")
            if admit(record.public_at, copy.binding.cutoff)
            and date.fromisoformat(record.id) <= day
        ),
        key=lambda record: record.id,
    )
    earliest = day - timedelta(days=look_back_days)
    if not bars or date.fromisoformat(bars[-1].id) < earliest:
        return copy.miss(TOOL, arguments, "no_records", notes)
    frame = pd.DataFrame(
        [
            {"date": bar.id, **{k.lower(): v for k, v in bar.payload.items()}}
            for bar in bars
        ]
    )
    values = wrap(frame)[indicator].to_dict()
    days = (earliest + timedelta(days=offset) for offset in range(look_back_days + 1))
    lines = [f"{d}: {values.get(d.isoformat(), NOT_TRADING)}" for d in days]
    return "\n".join(
        [
            *notes,
            f"## {indicator} values from {earliest} to {day}:\n",
            *lines,
            "",
            DESCRIPTIONS[indicator],
        ]
    )
