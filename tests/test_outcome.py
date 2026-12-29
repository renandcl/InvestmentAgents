"""Offline acceptance for the shared outcome classifier (spec 009 A4)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from isolation_helpers import study_options
from test_run_store import publish

from agents.hooks.outcome import classify_report
from runtime.core.context import RunConfig
from runtime.execution.lifecycle import create_run


class OutcomeTests(unittest.IsolatedAsyncioTestCase):
    def test_reports_map_to_outcomes(self):
        for report, expected in (
            ("", ("FAILURE", "missing")),
            ("I'm sorry, but I can't help with that.", ("FAILURE", "refusal")),
            ("I cannot help with that.", ("FAILURE", "unparsed")),
            ("BUY looks early; HOLD for now.", ("FAILURE", "ambiguous")),
            ("Execution: NO-GO", ("REJECTED", "opening")),
            ("Final decision: **REJECTED**", ("REJECTED", "heading")),
            ("Final decision: HOLD\nRisk: a BUY adds risk.", ("HOLD", "heading")),
            ("**Recommendation:** **Hold** the position.", ("HOLD", "heading")),
            ("### Decision\n\n**Hold**\n\nWhy", ("HOLD", "heading")),
            ("### Decision\n* Buy\n* Hold\n* Sell", ("FAILURE", "unparsed")),
            ("### Recommended Action\n**HOLD** – keep it", ("HOLD", "heading")),
            ("BUY or SELL?\n**Final call:** **HOLD**", ("HOLD", "heading")),
            ("The final call to BUY is close.\nDecision: HOLD", ("HOLD", "heading")),
            ("Decision: Buy, Sell, or Hold.", ("FAILURE", "unparsed")),
            ("Decision: Buy, sell, or hold.", ("FAILURE", "unparsed")),
            ("Decision: Buy or hold until earnings.", ("FAILURE", "unparsed")),
            ("Decision: Hold, sell only if it falls.", ("HOLD", "heading")),
            ("Recommendation: Hold\nFinal decision: Sell", ("FAILURE", "unparsed")),
            ("The research recommendation (Buy AMZN)", ("FAILURE", "unparsed")),
            ("We SELL the position.", ("SELL", "opening")),
        ):
            with self.subTest(report=report):
                outcome = classify_report(report)
                self.assertEqual((outcome.label, outcome.cause), expected)

    async def test_a_refusal_is_a_succeeded_run_with_outcome_failure(self):
        class Root:
            def __init__(self, *, runtime):
                self.runtime = runtime

            async def invoke_async(self, message):
                publish(self.runtime.store, "investment_manager", "I'm sorry.")
                return SimpleNamespace(stop_reason="end_turn")

        with TemporaryDirectory() as temporary:
            config = RunConfig(
                "AAPL",
                "2025-08-01",
                output_root=Path(temporary),
                memory_mode="OFF",
                **study_options(),
            )
            result = await create_run(config).execute(
                Root, "go", "investment_manager_report"
            )
            state = json.loads(result.state_path.read_text(encoding="utf-8"))
        self.assertEqual(result.status, "SUCCEEDED")
        self.assertEqual(
            json.loads(state["outcome"]), {"label": "FAILURE", "cause": "refusal"}
        )


if __name__ == "__main__":
    unittest.main()
