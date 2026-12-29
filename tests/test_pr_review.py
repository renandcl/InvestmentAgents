"""Offline regressions for PR correctness, artifact and timeout findings."""

import io
import json
import queue
import sqlite3
import threading
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from isolation_helpers import new_runtime, study_options, write_dataset
from test_run_lifecycle import ReportingAgent

import main
from agents.hooks.contracts import ContractError
from agents.hooks.specs import AGENT_SPECS
from runtime.core.context import RunConfig
from runtime.core.errors import (
    InvalidRunConfig,
    RunExecutionError,
    RunNotWritable,
    SafeError,
    StateConflict,
)
from runtime.execution.lifecycle import create_run
from runtime.memory.client import RunMemory
from runtime.store.report import REPORT_AGENT_ORDER, render_report


class ReviewUnitTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.runtime = new_runtime(self.root)

    def test_status_checks_do_not_decode_full_inspection_and_observe_terminal_state(
        self,
    ):
        with patch.object(
            self.runtime.store, "inspect", side_effect=AssertionError("full inspection")
        ):
            self.runtime.assert_running()
            with self.runtime.store._transaction(write=True) as db:
                db.execute("UPDATE run SET status='FAILED'")
            with self.assertRaises(RunNotWritable):
                self.runtime.assert_running()

    def test_batch_chains_stop_resume_and_refuse_another_dataset(self):
        datasets = self.root / "datasets"
        dates = ["2026-01-09", "2026-01-16", "2026-01-23"]
        pairs = [(ticker, day) for ticker in ("AAPL", "MSFT") for day in dates]
        digest = write_dataset(datasets, "study", pairs)
        other = write_dataset(datasets, "other", pairs)
        calls, failing = [], {("MSFT", dates[1])}

        async def analyze(ticker, date, **options):
            calls.append((ticker, date))
            runtime = create_run(RunConfig(ticker, date, **options))
            if (ticker, date) in failing:
                safe = SafeError("ExecutionFailure", "invocation")
                raise RunExecutionError(runtime.context, "FAILED", safe)
            with runtime.store._transaction(write=True) as db:
                db.execute("UPDATE run SET status='SUCCEEDED'")
            return SimpleNamespace(run_id=runtime.context.run_id, status="SUCCEEDED")

        def batch(
            dataset_id,
            dataset_hash,
            output="study-runs",
            memory="OFF",
            style="EXTRACT",
            tickers=(),
            configuration="A1",
            decision=(),
        ):
            arguments = ["--dataset-id", dataset_id, "--dataset-hash", dataset_hash]
            arguments += [f"--ticker={ticker}" for ticker in tickers]
            arguments += ["--dataset-root", str(datasets)]
            arguments += ["--output-root", str(self.root / output)]
            arguments += ["--memory-mode", memory, "--memory-style", style]
            arguments += ["--configuration", configuration, *decision]
            with (
                patch.object(main, "run_analysis", side_effect=analyze),
                patch("sys.stdout", new_callable=io.StringIO) as output,
            ):
                return main.main(arguments), output.getvalue()

        status, output = batch("study", digest)
        self.assertEqual(status, 1)
        self.assertIn("MSFT incomplete", output)
        self.assertEqual(
            calls,
            [("AAPL", day) for day in dates]
            + [("MSFT", dates[0])]
            + [("MSFT", dates[1])] * 3,
        )
        calls.clear()
        failing.clear()
        for database in (self.root / "study-runs").glob("*/*/run.sqlite3"):
            with closing(sqlite3.connect(database)) as db, db:
                db.execute(
                    "UPDATE run SET config="
                    "json_remove(config,'$.memory_style','$.configuration')"
                )
        interrupted = next((self.root / "study-runs").iterdir()) / uuid4().hex
        interrupted.mkdir()
        (interrupted / "run.sqlite3").touch()
        self.assertEqual(batch("study", digest)[0], 0)
        self.assertEqual(calls, [("MSFT", dates[1]), ("MSFT", dates[2])])
        calls.clear()
        self.assertEqual(batch("other", other)[0], 1)
        standalone = {"dataset_id": "other", "dataset_hash": other}
        create_run(
            RunConfig(
                "AAPL",
                dates[0],
                output_root=self.root / "standalone",
                dataset_root=datasets,
                **standalone,
            )
        )
        self.assertEqual(batch("study", digest, "standalone")[0], 1)
        with patch.object(main, "SOURCE_POLICY", "older-sources"):
            self.assertEqual(batch("study", digest)[0], 1)
        self.assertEqual(batch("study", digest, memory="PERSISTENT")[0], 1)
        self.assertEqual(batch("study", digest, configuration="A0")[0], 1)
        self.assertEqual(calls, [])
        self.assertEqual(batch("study", digest, "persistent", "PERSISTENT")[0], 0)
        (self.root / "persistent" / "batch.sqlite3").unlink()
        styles = batch("study", digest, "persistent", "PERSISTENT", "REFLECT")
        self.assertEqual(styles[0], 1)
        self.assertEqual(batch("study", digest, "persistent", "PERSISTENT")[0], 0)
        calls.clear()
        self.assertEqual(batch("study", digest, "one", tickers=["MSFT"])[0], 0)
        self.assertEqual(calls, [("MSFT", day) for day in dates])
        self.assertEqual(batch("study", digest, "one", tickers=["TSLA"])[0], 1)
        # Five settings, as claims were written before configurations existed.
        claimed = ("study", digest, main.SOURCE_POLICY, "OFF", "REFLECT")
        (self.root / "claimed").mkdir()
        main.claim_root(self.root / "claimed", claimed)
        self.assertEqual(batch("study", digest, "claimed", tickers=["MSFT"])[0], 1)
        self.assertEqual(calls, [("MSFT", day) for day in dates])
        # Such a root is A1: it refuses A0 and still runs A1.
        (self.root / "old").mkdir()
        main.claim_root(self.root / "old", claimed[:4] + ("EXTRACT",))
        self.assertEqual(batch("study", digest, "old", configuration="A0")[0], 1)
        self.assertEqual(calls, [("MSFT", day) for day in dates])
        self.assertEqual(batch("study", digest, "old", tickers=["MSFT"])[0], 0)
        # Two A2 batches that differ only in seed never share a root (spec 009 A2).
        limits = ("--max-volatility=0.6", "--max-misses=3")
        for seed, status in (("1", 0), ("1", 0), ("2", 1)):
            options = (*limits, f"--seed={seed}")
            result = batch("study", digest, "a2", configuration="A2", decision=options)
            self.assertEqual(result[0], status)

    def test_report_follows_workflow_with_final_decision_last(self):
        values = self.runtime.store.read_snapshot().values
        order = [agent for agent in REPORT_AGENT_ORDER if agent != "single_agent"]
        self.assertEqual(set(REPORT_AGENT_ORDER), set(AGENT_SPECS))
        values.update({AGENT_SPECS[agent].output_keys[0]: agent for agent in order})
        report = render_report(values)
        headers = [line for line in report.splitlines() if line.startswith("## ")]
        self.assertEqual(
            headers,
            [
                "## " + AGENT_SPECS[agent].output_keys[0].replace("_", " ").title()
                for agent in order
            ],
        )
        self.assertEqual(headers[-1], "## Investment Manager Report")

    def test_memory_deadline_is_configurable_and_timeout_aborts_owned_worker(self):
        runtime = create_run(
            RunConfig(
                "AAPL",
                "2025-08-01",
                output_root=self.root,
                memory_request_timeout=3600,
                **study_options(),
            )
        )
        runtime.store.transition("CREATED", "RUNNING")
        memory = RunMemory.__new__(RunMemory)
        memory.runtime = runtime
        memory.process = Mock()
        memory.process.poll.return_value = None
        memory._closed = False
        memory._lock = threading.Lock()
        memory._responses = Mock()
        memory._responses.get.return_value = '{"ok": true, "result": "done"}'
        with patch.object(memory, "abort") as abort:
            self.assertEqual(
                memory._request({"method": "add", "memory": "fixture"}), "done"
            )
            memory._responses.get.assert_called_once_with(timeout=3600)
            abort.assert_not_called()
            memory._responses.get.side_effect = queue.Empty
            with self.assertRaises(ContractError):
                memory._request({"method": "add", "memory": "fixture"})
            abort.assert_called_once()
        self.assertEqual(
            runtime.store.inspect()["config"]["memory_request_timeout"], 3600
        )
        for value in (0, -1, float("nan"), float("inf"), 86401, True):
            with self.subTest(timeout=value), self.assertRaises(InvalidRunConfig):
                RunConfig(
                    "AAPL",
                    "2025-08-01",
                    memory_request_timeout=value,
                    **study_options(),
                )


class ArtifactFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_export_never_claims_success_when_commit_fails(self):
        with TemporaryDirectory() as temporary:
            runtime = create_run(
                RunConfig(
                    "AAPL",
                    "2025-08-01",
                    output_root=Path(temporary),
                    **study_options(),
                )
            )
            with patch.object(
                runtime.store, "commit_success", side_effect=StateConflict("conflict")
            ):
                with self.assertRaises(RunExecutionError):
                    await runtime.execute(
                        ReportingAgent, "Decision", "investment_manager_report"
                    )
            state = json.loads(runtime.context.path("shared_document.json").read_text())
            self.assertNotIn("status", state)
            self.assertEqual(state["lifecycle_status_source"], "run.sqlite3")
            self.assertIn(
                "Analysis snapshot", runtime.context.path("report.md").read_text()
            )
            self.assertEqual(runtime.store.status(), "FAILED")
            self.assertFalse(runtime.store.inspect()["artifacts"])
            self.assertEqual(
                json.loads(runtime.context.path("manifest.json").read_text())["status"],
                "FAILED",
            )


if __name__ == "__main__":
    unittest.main()
