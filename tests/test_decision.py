"""Offline acceptance for the decision contracts and policy (spec 009 A8, A9)."""

import math
import unittest
from datetime import date, timedelta
from types import SimpleNamespace

from pydantic import ValidationError

from runtime.decision.contracts import (
    Decision,
    Evidence,
    PolicyLimits,
    Probabilities,
    RiskMetrics,
)
from runtime.decision.policy import PolicyEngine
from runtime.decision.risk import risk_metrics

SIGNAL = {
    "direction": "POSITIVE",
    "strength": 0.7,
    "confidence": 0.6,
    "risk_flags": ["valuation"],
}
SOURCES = ("fundamentals", "market", "news", "social")
RISK = RiskMetrics(
    volatility_20d=0.3,
    volatility_60d=0.3,
    return_5d=0.01,
    return_20d=0.02,
    drawdown_60d=-0.1,
    misses=1,
)


class DecisionTests(unittest.TestCase):
    def test_evidence_with_an_action_field_is_refused(self):
        Evidence.model_validate(dict.fromkeys(SOURCES, SIGNAL))
        for extra in ({"action": "BUY"}, {"verdict": "BUY"}):
            with self.assertRaises(ValidationError):
                Evidence.model_validate(dict.fromkeys(SOURCES, SIGNAL | extra))

    def test_the_policy_rejects_abstains_and_authorizes(self):
        limits = PolicyLimits(max_volatility=0.5, max_misses=2, tau_low=0.4)
        decision = Decision(
            action="SELL",
            probabilities=Probabilities(BUY=0.2, HOLD=0.2, SELL=0.6),
            confidence=0.6,
            provider="fixture",
        )
        unsure = decision.model_copy(update={"confidence": 0.3})
        volatile = RISK.model_copy(update={"volatility_20d": 0.8})
        blind = RISK.model_copy(update={"misses": 3})
        for reply, risk, expected in (
            (decision, volatile, ("REJECTED", "volatility_limit")),
            (decision, blind, ("REJECTED", "missing_data")),
            (None, RISK, ("REJECTED", "invalid_decision")),
            (unsure, RISK, ("ABSTAIN", "low_confidence")),
            (decision, RISK, ("SELL", "authorized")),
        ):
            with self.subTest(expected=expected):
                outcome = PolicyEngine(limits).evaluate(reply, risk)
                self.assertEqual((outcome.label, outcome.cause), expected)

    def test_risk_metrics_come_from_prices_and_misses(self):
        closes = [100.0, 110.0] * 30 + [100.0]
        bars = [
            SimpleNamespace(
                id=(date(2026, 1, 1) + timedelta(days=i)).isoformat(),
                payload={"Close": close},
            )
            for i, close in enumerate(closes)
        ]
        copy = SimpleNamespace(records=lambda source: bars[::-1])
        reasons = ("no_records", "before_lookback", "news_unreachable")
        misses = [{"reason": reason} for reason in reasons]
        risk = risk_metrics(copy, misses)
        daily = math.log(1.1) * math.sqrt(20 / 19)
        self.assertAlmostEqual(risk.volatility_20d, daily * math.sqrt(252))
        self.assertAlmostEqual(risk.return_5d, 100 / 110 - 1)
        self.assertAlmostEqual(risk.return_20d, 0)
        self.assertAlmostEqual(risk.drawdown_60d, 100 / 110 - 1)
        self.assertEqual(risk.misses, 1)


if __name__ == "__main__":
    unittest.main()
