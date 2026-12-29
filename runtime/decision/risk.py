"""Risk metrics from the frozen copy, without a model (spec 009 DL-010)."""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from agents.hooks.contracts import ContractError
from runtime.decision.contracts import RiskMetrics

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

TRADING_DAYS = 252
LONGEST_WINDOW = 60
# Notes on a request that was still served; its own refusal or empty reply is logged apart.
SERVED_REASONS = frozenset({"before_lookback", "news_unreachable"})


def _volatility(closes: Sequence[float], days: int) -> float:
    window = closes[-days - 1 :]
    returns = [math.log(b / a) for a, b in zip(window, window[1:])]
    return statistics.stdev(returns) * math.sqrt(TRADING_DAYS)


def _drawdown(closes: Sequence[float]) -> float:
    peak, worst = closes[0], 0.0
    for close in closes:
        peak = max(peak, close)
        worst = min(worst, close / peak - 1)
    return worst


def risk_metrics(copy: FrozenCopy, misses: Sequence[Mapping[str, Any]]) -> RiskMetrics:
    bars = sorted(copy.records("prices"), key=lambda record: record.id)
    closes = [bar.payload["Close"] for bar in bars]
    if len(closes) <= LONGEST_WINDOW:
        raise ContractError("The copy has too few prices for the risk metrics")
    return RiskMetrics(
        volatility_20d=_volatility(closes, 20),
        volatility_60d=_volatility(closes, 60),
        return_5d=closes[-1] / closes[-6] - 1,
        return_20d=closes[-1] / closes[-21] - 1,
        drawdown_60d=_drawdown(closes[-LONGEST_WINDOW - 1 :]),
        misses=sum(miss["reason"] not in SERVED_REASONS for miss in misses),
    )
