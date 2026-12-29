"""Offline acceptance for configuration A2, the structured harness (spec 009 A2)."""

import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from isolation_helpers import study_options, write_dataset
from test_decision import SIGNAL, SOURCES
from test_run_store import publish

from agents.structured_harness.harness import StructuredHarness
from runtime.core.context import RunConfig
from runtime.core.errors import InvalidRunConfig
from runtime.decision.contracts import DecisionSettings, PolicyLimits
from runtime.execution.lifecycle import create_run

SETTINGS = DecisionSettings(
    limits=PolicyLimits(max_volatility=0.5, max_misses=2), seed=3
)
ANALYSTS = (
    "fundamentals_analyst",
    "market_analyst",
    "news_analyst",
    "social_media_analyst",
)
PRICES = [
    {
        "id": (date(2025, 5, 1) + timedelta(days=day)).isoformat(),
        "payload": {"Close": 100.0 + day % 2},
        "public_at": "2025-07-31T20:00:00Z",
        "source": "prices",
    }
    for day in range(61)
]


class Coordinator:
    def __init__(self, *, runtime):
        self.runtime = runtime

    async def invoke_async(self, message):
        for agent in (*ANALYSTS, "analyst_coordinator"):
            publish(self.runtime.store, agent, f"{agent} text")
        return SimpleNamespace(stop_reason="end_turn")


class StructuredHarnessTests(unittest.IsolatedAsyncioTestCase):
    def config(self, **options):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        options = (
            study_options() | {"output_root": root, "memory_mode": "OFF"} | options
        )
        return RunConfig("AAPL", "2025-08-01", **options)

    def test_an_a2_run_records_its_decision_settings(self):
        runtime = create_run(self.config(configuration="A2", decision=SETTINGS))
        recorded = runtime.store.inspect()["config"]["decision"]
        self.assertEqual((recorded["seed"], recorded["temperature"]), (3, 0.0))
        for options in ({"configuration": "A2"}, {"decision": SETTINGS}):
            with self.assertRaises(InvalidRunConfig):
                self.config(**options)

    async def test_an_a2_run_commits_evidence_risk_decision_and_outcome(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        files = (("prices.json", {"records": PRICES}),)
        digest = write_dataset(root, "study", [("AAPL", "2025-08-01")], files)
        config = self.config(
            configuration="A2",
            decision=SETTINGS,
            dataset_root=root,
            dataset_id="study",
            dataset_hash=digest,
        )
        replies = (
            json.dumps(dict.fromkeys(SOURCES, SIGNAL)),
            json.dumps({"BUY": 0.7, "HOLD": 0.2, "SELL": 0.1}),
        )
        with (
            patch("agents.structured_harness.harness.AnalystCoordinator", Coordinator),
            patch(
                "runtime.decision.structured.complete", AsyncMock(side_effect=replies)
            ) as complete,
        ):
            result = await create_run(config).execute(
                StructuredHarness, "go", "analyst_coordinator_report"
            )
        values = json.loads(result.state_path.read_text(encoding="utf-8"))
        report = result.report_path.read_text(encoding="utf-8")
        self.assertIn(f"## Policy Outcome\n\n{values['outcome']}", report)
        state = {
            key: json.loads(values[key])
            for key in ("evidence", "risk", "decision", "outcome")
        }
        self.assertEqual(state["evidence"]["signals"]["news"]["strength"], 0.7)
        self.assertEqual(state["risk"]["misses"], 0)
        self.assertEqual(state["decision"]["confidence"], 0.7)
        self.assertEqual(
            (state["outcome"]["label"], state["outcome"]["cause"]),
            ("BUY", "authorized"),
        )
        self.assertEqual([c.kwargs["seed"] for c in complete.await_args_list], [3, 3])


if __name__ == "__main__":
    unittest.main()
