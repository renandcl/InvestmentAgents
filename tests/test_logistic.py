"""Offline acceptance for the logistic decision model (spec 009 DL-014)."""

import unittest

from test_decision import RISK, SIGNAL, SOURCES

from runtime.decision.contracts import Action, Evidence, Signals
from runtime.decision.logistic import LogisticProvider, features, fit


def signals(direction: str) -> Signals:
    return Signals.model_validate(
        dict.fromkeys(SOURCES, SIGNAL | {"direction": direction})
    )


class LogisticTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_fitted_model_decides_from_the_signals(self):
        rows = {
            Action.BUY: features(signals("POSITIVE"), RISK),
            Action.HOLD: features(signals("NEUTRAL"), RISK),
            Action.SELL: features(signals("NEGATIVE"), RISK),
        }
        model = fit(
            [*rows.values()] * 10, [*rows] * 10, cutoff="2026-06-01", penalty=0.01
        )
        self.assertEqual((model.rows, len(model.mean)), (30, 14))
        for action, direction in (("BUY", "POSITIVE"), ("SELL", "NEGATIVE")):
            evidence = Evidence(signals=signals(direction), report_hashes={})
            decision = await LogisticProvider(model).decide(evidence, RISK)
            self.assertEqual(decision.action, action)
            self.assertEqual(decision.provider, f"logistic:{model.sha256}")


if __name__ == "__main__":
    unittest.main()
