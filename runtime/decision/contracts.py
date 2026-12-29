"""Typed state between generation, decision and policy (spec 009 DL-009 to DL-012)."""

from __future__ import annotations

import math
from enum import StrEnum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema, model_validator

# Bedrock refuses minimum and maximum in a reply schema; pydantic still checks them.
type Share = Annotated[float, Field(ge=0, le=1), WithJsonSchema({"type": "number"})]


class Contract(BaseModel):
    """Immutable; an undeclared field, such as an analyst's verdict, is refused."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Direction(StrEnum):
    POSITIVE = "POSITIVE"
    NEUTRAL = "NEUTRAL"
    NEGATIVE = "NEGATIVE"


class Signal(Contract):
    """What one analyst report says about the ticker, never what to do about it."""

    direction: Direction
    strength: Share
    confidence: Share
    risk_flags: tuple[str, ...]


class Signals(Contract):
    """The extraction model's reply: one signal per source."""

    fundamentals: Signal
    market: Signal
    news: Signal
    social: Signal


class Evidence(Contract):
    signals: Signals
    report_hashes: dict[str, str]


class RiskMetrics(Contract):
    """Fractions, not percentages; volatility is annualized."""

    volatility_20d: float
    volatility_60d: float
    return_5d: float
    return_20d: float
    drawdown_60d: float
    misses: int


class Action(StrEnum):
    BUY = "BUY"
    HOLD = "HOLD"
    SELL = "SELL"


class Probabilities(Contract):
    BUY: Share
    HOLD: Share
    SELL: Share

    @model_validator(mode="after")
    def sum_to_one(self) -> Self:
        if not math.isclose(self.BUY + self.HOLD + self.SELL, 1, abs_tol=0.01):
            raise ValueError("Probabilities must sum to 1")
        return self


class Decision(Contract):
    action: Action
    probabilities: Probabilities
    confidence: Share
    provider: str


class PolicyLimits(Contract):
    """Fixed before the confirmatory runs; `max_volatility` bounds `volatility_20d`."""

    max_volatility: float
    max_misses: int
    tau_low: Share = 0.0


class DecisionSettings(Contract):
    """How `A2` decides; seed and temperature go to its evidence and decision calls."""

    limits: PolicyLimits
    seed: int = 0
    temperature: float = 0.0
    confidence_samples: Annotated[int, Field(ge=1)] = 1


class ReplaySource(Contract):
    """What an `A3` run decides from, and with which fitted model."""

    run_id: str
    evidence_sha256: str
    model_sha256: str
