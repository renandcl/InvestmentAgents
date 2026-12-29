"""The study's direction label, distinct from the reflection grade (spec 009 DL-006)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from runtime.decision.contracts import Action, Contract

if TYPE_CHECKING:
    from runtime.providers.outcomes import Outcome


class LabelRule(Contract):
    """Fractions; `cost` is one trade's round trip. Fixed before confirmatory runs."""

    epsilon: float
    cost: float
    excess: bool

    def action(self, outcome: Outcome) -> Action:
        gross = outcome.excess_return if self.excess else outcome.ticker_return
        if gross - self.cost > self.epsilon:
            return Action.BUY
        return Action.SELL if gross + self.cost < -self.epsilon else Action.HOLD
