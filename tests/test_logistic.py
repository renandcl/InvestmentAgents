"""Offline acceptance for the logistic decision model (spec 009 DL-014)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from test_decision import RISK, SIGNAL, SOURCES
from test_reflection_run import DATES, study
from test_structured_harness import SETTINGS

from runtime.core.context import RunConfig
from runtime.decision.contracts import Action, Evidence, Signals
from runtime.decision.labels import LabelRule
from runtime.decision.logistic import LogisticProvider, features, fit
from runtime.execution.lifecycle import create_run
from runtime.providers.dataset import DatasetMismatch
from utils.fit_decision_model import fit_batch

RULE = LabelRule(epsilon=0.01, cost=0.002, excess=False)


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
            [*rows.values()] * 10,
            [*rows] * 10,
            cutoff="2026-06-01",
            penalty=0.01,
            labels=RULE,
        )
        self.assertEqual((model.rows, len(model.mean)), (30, 14))
        for action, direction in (("BUY", "POSITIVE"), ("SELL", "NEGATIVE")):
            evidence = Evidence(signals=signals(direction), report_hashes={})
            decision = await LogisticProvider(model).decide(evidence, RISK)
            self.assertEqual(decision.action, action)
            self.assertEqual(decision.provider, f"logistic:{model.sha256}")

    def test_fitting_refuses_an_outcome_not_public_before_the_cutoff(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            digest = study(root)
            for ticker in ("AAPL", "MSFT"):
                for date, status in ((DATES[0], "SUCCEEDED"), (DATES[1], "FAILED")):
                    config = RunConfig(
                        ticker,
                        date,
                        output_root=root / "runs" / ticker,
                        memory_mode="OFF",
                        configuration="A2",
                        decision=SETTINGS,
                        dataset_id="study",
                        dataset_hash=digest,
                        dataset_root=root / "datasets",
                    )
                    store = create_run(config).store
                    store.transition("CREATED", "RUNNING")
                    evidence = {"signals": signals("POSITIVE"), "report_hashes": {}}
                    store.commit_results(
                        {
                            "evidence": Evidence(**evidence).model_dump(),
                            "risk": RISK.model_dump(),
                        }
                    )
                    with store._transaction(write=True) as db:
                        db.execute("UPDATE run SET status=?", [status])
            options = {"through": DATES[1], "labels": RULE, "penalty": 0.01}
            source = (root / "runs", root / "datasets" / "study", digest)
            with self.assertRaises(DatasetMismatch):
                fit_batch(*source, cutoff=DATES[1], **options)
            model = fit_batch(*source, cutoff=DATES[2], **options)
        self.assertEqual((model.rows, model.cutoff), (2, DATES[2]))
        # AAPL gained 4% and MSFT nothing: one BUY and one HOLD.
        shares = model.probabilities(features(signals("POSITIVE"), RISK))
        self.assertGreater(min(shares.BUY, shares.HOLD), shares.SELL)


if __name__ == "__main__":
    unittest.main()
