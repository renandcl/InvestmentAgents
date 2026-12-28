"""Deterministic authorization of a decision (spec 009 DL-012)."""

from __future__ import annotations

from dataclasses import dataclass

from agents.hooks.outcome import OutcomeLabel, RunOutcome
from runtime.decision.contracts import Decision, PolicyLimits, RiskMetrics


@dataclass(frozen=True)
class PolicyEngine:
    limits: PolicyLimits

    def evaluate(self, decision: Decision | None, risk: RiskMetrics) -> RunOutcome:
        """Authorize, withhold or reject; None is a reply that failed its schema."""
        if risk.volatility_20d > self.limits.max_volatility:
            return RunOutcome(OutcomeLabel.REJECTED, "volatility_limit")
        if risk.misses > self.limits.max_misses:
            return RunOutcome(OutcomeLabel.REJECTED, "missing_data")
        if decision is None:
            return RunOutcome(OutcomeLabel.REJECTED, "invalid_decision")
        if decision.confidence < self.limits.tau_low:
            return RunOutcome(OutcomeLabel.ABSTAIN, "low_confidence")
        return RunOutcome(OutcomeLabel(decision.action), "authorized")
