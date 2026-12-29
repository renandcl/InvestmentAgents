"""Offline acceptance for the evidence orchestrator (spec 009 DL-009)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from isolation_helpers import new_runtime
from strands import tool
from test_decision import SIGNAL, SOURCES
from test_run_integration import WorkflowModel
from test_run_store import publish

from agents.evidence_orchestrator.agent import EvidenceOrchestrator
from agents.hooks.contracts import ContractError

ANALYSTS = (
    "fundamentals_analyst",
    "market_analyst",
    "news_analyst",
    "social_media_analyst",
)
VERDICT = dict.fromkeys(SOURCES, SIGNAL | {"action": "BUY"})


def fake_analysts(orchestrator):
    """Sets one tool per analyst that commits its report, as the real ones do."""

    def analyst(agent_id):
        @tool(name=agent_id, description=agent_id)
        def report(message: str) -> str:
            publish(orchestrator.runtime.store, agent_id, f"{agent_id} text")
            return f"{agent_id} text"

        return report

    orchestrator.tools = [analyst(agent_id) for agent_id in ANALYSTS]


class ReplyModel(WorkflowModel):
    """Takes each reply in turn: text, ANALYSTS calls the analysts, else the typed tool."""

    def __init__(self, *replies):
        super().__init__("structured")
        self.replies, self.prompts = iter(replies), []

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        self.prompts.append(json.dumps(messages))
        reply = next(self.replies)
        if isinstance(reply, str):
            yield {"messageStart": {"role": "assistant"}}
            yield {"contentBlockDelta": {"delta": {"text": reply}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
            return
        names = {spec["name"] for spec in tool_specs}
        (typed,) = names - {*ANALYSTS, "ask_decision_model"}
        calls = (
            [(agent_id, {"message": "report"}) for agent_id in ANALYSTS]
            if reply is ANALYSTS
            else [
                ("ask_decision_model" if "question" in call else typed, call)
                for call in (reply if isinstance(reply, list) else [reply])
            ]
        )
        yield {"messageStart": {"role": "assistant"}}
        for name, arguments in calls:
            start = {"toolUseId": f"{name}-{len(self.prompts)}", "name": name}
            yield {"contentBlockStart": {"start": {"toolUse": start}}}
            delta = {"toolUse": {"input": json.dumps(arguments)}}
            yield {"contentBlockDelta": {"delta": delta}}
            yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "tool_use"}}


class EvidenceOrchestratorTests(unittest.IsolatedAsyncioTestCase):
    async def gather(self, *replies):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        runtime = new_runtime(Path(temporary.name))
        self.model = ReplyModel(*replies)
        with (
            patch.object(EvidenceOrchestrator, "_init_tools", fake_analysts),
            patch(
                "agents.evidence_orchestrator.agent.OpenAIModel",
                return_value=self.model,
            ),
        ):
            return await EvidenceOrchestrator(runtime=runtime).gather("go")

    async def test_evidence_needs_the_four_reports_and_no_verdict(self):
        typed = dict.fromkeys(SOURCES, SIGNAL)
        evidence = await self.gather(typed, ANALYSTS, VERDICT, ANALYSTS, typed)
        self.assertEqual(evidence.news.strength, 0.7)
        _, early, reported, refused, repeated = self.model.prompts
        self.assertIn("Call the analysts first", early)
        self.assertIn("social_media_analyst text", reported)
        self.assertIn("Validation failed", refused)
        self.assertEqual(repeated.count("All reports are saved"), len(ANALYSTS))

    async def test_evidence_written_as_text_without_the_reports_fails(self):
        with self.assertRaisesRegex(ContractError, "no valid evidence"):
            await self.gather(
                "Done.", json.dumps(dict.fromkeys(SOURCES, SIGNAL), default=str)
            )

    async def test_an_orchestrator_that_never_gives_valid_evidence_fails(self):
        with self.assertRaises(ContractError):
            await self.gather(ANALYSTS, *[VERDICT] * 9)
        self.assertEqual(len(self.model.prompts), 6)


if __name__ == "__main__":
    unittest.main()
