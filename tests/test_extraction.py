"""Offline acceptance for the evidence extraction call (spec 009 DL-009)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from isolation_helpers import new_runtime
from test_decision import SIGNAL, SOURCES
from test_run_integration import WorkflowModel

from agents.hooks.contracts import ContractError
from runtime.decision.extraction import REPORT_KEYS, extract_evidence

VERDICT = dict.fromkeys(SOURCES, SIGNAL | {"action": "BUY"})


class ReplyModel(WorkflowModel):
    """Calls the only tool it is given with each reply in turn."""

    def __init__(self, *replies):
        super().__init__("structured")
        self.replies, self.prompts = iter(replies), []

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        self.prompts.append(json.dumps(messages))
        tool = {
            "toolUseId": f"reply-{len(self.prompts)}",
            "name": tool_specs[0]["name"],
        }
        reply = {"toolUse": {"input": json.dumps(next(self.replies))}}
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockStart": {"start": {"toolUse": tool}}}
        yield {"contentBlockDelta": {"delta": reply}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "tool_use"}}


class ExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def extract(self, *replies):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        runtime = new_runtime(Path(temporary.name))
        reports = {key: f"{source} text" for source, key in REPORT_KEYS.items()}
        self.model = ReplyModel(*replies)
        with patch("runtime.decision.structured.OpenAIModel", return_value=self.model):
            return await extract_evidence(runtime, reports)

    async def test_a_verdict_is_refused_and_the_second_reply_becomes_evidence(self):
        evidence = await self.extract(VERDICT, dict.fromkeys(SOURCES, SIGNAL))
        self.assertEqual(evidence.news.strength, 0.7)
        first, second = self.model.prompts
        self.assertIn("social text", first)
        self.assertIn("Validation failed", second)

    async def test_a_second_refusal_fails_the_extraction(self):
        with self.assertRaises(ContractError):
            await self.extract(VERDICT, VERDICT, dict.fromkeys(SOURCES, SIGNAL))
        self.assertEqual(len(self.model.prompts), 2)


if __name__ == "__main__":
    unittest.main()
