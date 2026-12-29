"""Offline acceptance for configuration A3, the decision replay (spec 009 A10)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_decision import RISK
from test_logistic import RULE, signals
from test_reflection_run import DATES, study
from test_structured_harness import SETTINGS

from runtime.core.context import RunConfig
from runtime.decision.contracts import Action, Evidence
from runtime.decision.logistic import features, fit
from runtime.execution.lifecycle import create_run
from utils.analyze_runs import attach_usage, load_runs
from utils.replay_decisions import replay


class ReplayTests(unittest.TestCase):
    def test_a_replay_calls_no_model_and_records_its_source(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            dataset = {
                "dataset_id": "study",
                "dataset_hash": study(root),
                "dataset_root": root / "datasets",
            }
            sources = []
            for date in DATES:
                config = RunConfig(
                    "AAPL",
                    date,
                    output_root=root / "a2" / "aapl",
                    memory_mode="OFF",
                    configuration="A2",
                    decision=SETTINGS,
                    **dataset,
                )
                runtime = create_run(config)
                runtime.store.transition("CREATED", "RUNNING")
                evidence = Evidence(signals=signals("POSITIVE"), report_hashes={})
                runtime.store.commit_results(
                    {"evidence": evidence.model_dump(), "risk": RISK.model_dump()}
                )
                with runtime.store._transaction(write=True) as db:
                    db.execute("UPDATE run SET status='SUCCEEDED'")
                sources.append(runtime.context.run_id)
            interrupted = root / "a2" / "aapl" / "interrupted" / "run.sqlite3"
            interrupted.parent.mkdir()
            interrupted.touch()
            rows = [features(signals(d), RISK) for d in ("POSITIVE", "NEGATIVE")]
            model = fit(
                rows,
                [Action.BUY, Action.SELL],
                cutoff=DATES[1],
                penalty=0.01,
                labels=RULE,
            )
            with patch("runtime.execution.completion.AsyncOpenAI") as client:
                count = replay(
                    root / "a2", root / "a3", model, SETTINGS.limits, **dataset
                )
            client.assert_not_called()
            runs = load_runs(root / "a3")
            attach_usage(runs, root / "no-mlflow.db")
            configs = [
                json.loads(path.read_text(encoding="utf-8"))["config"]
                for path in (root / "a3").glob("*/*/manifest.json")
            ]
        self.assertEqual(count, 2)  # The first date precedes the model's cutoff.
        self.assertEqual({run["decision"] for run in runs}, {"BUY"})
        self.assertEqual([run["usage"]["input"] for run in runs], [0, 0])
        self.assertEqual({c["source"]["run_id"] for c in configs}, set(sources[1:]))
        self.assertEqual({c["source"]["model_sha256"] for c in configs}, {model.sha256})


if __name__ == "__main__":
    unittest.main()
