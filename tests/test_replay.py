"""Offline acceptance for configuration A3, the decision replay (spec 009 A10)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from isolation_helpers import study_options
from test_decision import RISK, SIGNAL, SOURCES
from test_structured_harness import LIMITS

import main
from runtime.core.context import RunConfig
from runtime.core.errors import RunExecutionError
from runtime.decision.contracts import Evidence, PolicyLimits, Probabilities
from runtime.decision.provider import most_probable
from runtime.execution.lifecycle import create_run


class ReplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_replay_calls_no_agent_and_records_its_source(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        options = study_options() | {"memory_mode": "OFF", "policy_limits": LIMITS}
        evidence = Evidence(**dict.fromkeys(SOURCES, SIGNAL))
        source = create_run(
            RunConfig(
                "AAPL",
                "2025-08-01",
                **options | {"output_root": root / "a2/aapl", "configuration": "A2"},
            )
        )
        source.store.transition("CREATED", "RUNNING")
        source.store.commit_results(
            {"evidence": evidence.model_dump(), "risk": RISK.model_dump()}
        )
        with source.store._transaction(write=True) as db:
            db.execute("UPDATE run SET status='SUCCEEDED'")
        answer = most_probable(Probabilities(BUY=0.1, HOLD=0.2, SELL=0.7), "jev")
        with (
            patch(
                "agents.structured_harness.replay.ask", AsyncMock(return_value=answer)
            ) as ask,
            patch("strands.Agent.invoke_async") as agent,
            patch.dict(
                "os.environ",
                {"TYPESAFE_API_KEY": "key"},  # pragma: allowlist secret
            ),
        ):
            options |= {
                "output_root": root / "a3/aapl",
                "configuration": "A3",
                "source_root": root / "a2",
                "decision_model": "jev-1.14.0",
            }
            result = await main.run_analysis("AAPL", "2025-08-01", **options)
            options["policy_limits"] = PolicyLimits(max_volatility=0.9, max_misses=2)
            with self.assertRaises(RunExecutionError):
                await main.run_analysis("AAPL", "2025-08-01", **options)
        agent.assert_not_called()
        ask.assert_awaited_once()
        self.assertEqual(ask.await_args.args[2:], (evidence, RISK))
        values = json.loads(result.state_path.read_text(encoding="utf-8"))
        self.assertEqual(
            json.loads(values["source"]), {"run_id": source.context.run_id}
        )
        self.assertEqual(json.loads(values["outcome"])["label"], "SELL")


if __name__ == "__main__":
    unittest.main()
