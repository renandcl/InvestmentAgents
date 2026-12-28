"""Offline acceptance for the decision contracts and risk metrics (spec 009 A8)."""

import math
import unittest
from datetime import date, timedelta
from types import SimpleNamespace

from pydantic import ValidationError

from runtime.decision.contracts import Evidence
from runtime.decision.risk import risk_metrics

SIGNAL = {
    "direction": "POSITIVE",
    "strength": 0.7,
    "confidence": 0.6,
    "risk_flags": ["valuation"],
}
SOURCES = ("fundamentals", "market", "news", "social")


class DecisionTests(unittest.TestCase):
    def test_evidence_with_an_action_field_is_refused(self):
        Evidence.model_validate(dict.fromkeys(SOURCES, SIGNAL))
        for extra in ({"action": "BUY"}, {"verdict": "BUY"}):
            with self.assertRaises(ValidationError):
                Evidence.model_validate(dict.fromkeys(SOURCES, SIGNAL | extra))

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
        misses = [{"reason": "no_records"}, {"reason": "before_lookback"}]
        risk = risk_metrics(copy, misses)
        daily = math.log(1.1) * math.sqrt(20 / 19)
        self.assertAlmostEqual(risk.volatility_20d, daily * math.sqrt(252))
        self.assertAlmostEqual(risk.return_5d, 100 / 110 - 1)
        self.assertAlmostEqual(risk.return_20d, 0)
        self.assertAlmostEqual(risk.drawdown_60d, 100 / 110 - 1)
        self.assertEqual(risk.misses, 1)


if __name__ == "__main__":
    unittest.main()
