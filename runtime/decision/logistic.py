"""Multinomial logistic decision model over evidence and risk (spec 009 DL-014)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from runtime.decision.contracts import (
    Action,
    Contract,
    Decision,
    Direction,
    Evidence,
    Probabilities,
    RiskMetrics,
    Signals,
)
from runtime.decision.labels import LabelRule
from runtime.decision.provider import decision_from

SIGN = {Direction.POSITIVE: 1, Direction.NEUTRAL: 0, Direction.NEGATIVE: -1}
ACTIONS = tuple(Action)
ITERATIONS = 5000


def features(signals: Signals, risk: RiskMetrics) -> list[float]:
    """Signed strength and confidence per source, then the risk metrics."""
    values: list[float] = []
    for source in Signals.model_fields:
        signal = getattr(signals, source)
        values += [SIGN[signal.direction] * signal.strength, signal.confidence]
    return values + [float(value) for value in risk.model_dump().values()]


def _softmax(scores: np.ndarray) -> np.ndarray:
    exponent = np.exp(scores - scores.max(axis=-1, keepdims=True))
    return exponent / exponent.sum(axis=-1, keepdims=True)


class LogisticModel(Contract):
    """Fitted on `rows` outcomes that were all public before `cutoff`."""

    cutoff: str
    rows: int
    penalty: float
    labels: LabelRule
    mean: tuple[float, ...]
    scale: tuple[float, ...]
    weights: tuple[tuple[float, ...], ...]

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode("utf-8")).hexdigest()

    def probabilities(self, values: Sequence[float]) -> Probabilities:
        standard = (np.array(values) - self.mean) / self.scale
        shares = _softmax(np.append(1.0, standard) @ np.array(self.weights))
        return Probabilities(**dict(zip(ACTIONS, shares.tolist())))


def fit(
    rows: Sequence[Sequence[float]],
    actions: Sequence[Action],
    *,
    cutoff: str,
    penalty: float,
    labels: LabelRule,
) -> LogisticModel:
    """Minimize the L2-penalized log loss; the intercepts are not penalized."""
    raw = np.array(rows)
    mean, scale = raw.mean(axis=0), raw.std(axis=0)
    scale[scale == 0] = 1.0
    x = np.column_stack([np.ones(len(raw)), (raw - mean) / scale])
    y = np.array([[action == other for other in ACTIONS] for action in actions])
    weights = np.zeros((x.shape[1], len(ACTIONS)))
    shrink = np.full((x.shape[1], 1), penalty)
    shrink[0] = 0.0
    step = 1 / (np.linalg.norm(x, 2) ** 2 / (2 * len(x)) + penalty)
    for _ in range(ITERATIONS):
        gradient = x.T @ (_softmax(x @ weights) - y) / len(x) + shrink * weights
        weights -= step * gradient
    return LogisticModel(
        cutoff=cutoff,
        rows=len(x),
        penalty=penalty,
        labels=labels,
        mean=mean.tolist(),
        scale=scale.tolist(),
        weights=weights.tolist(),
    )


@dataclass(frozen=True)
class LogisticProvider:
    model: LogisticModel

    async def decide(self, evidence: Evidence, risk: RiskMetrics) -> Decision:
        shares = self.model.probabilities(features(evidence.signals, risk))
        return decision_from(shares, f"logistic:{self.model.sha256}")
