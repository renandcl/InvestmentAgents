"""Offline acceptance for the decision contracts (spec 009 A8)."""

import unittest

from pydantic import ValidationError

from runtime.decision.contracts import Evidence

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


if __name__ == "__main__":
    unittest.main()
