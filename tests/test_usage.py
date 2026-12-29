"""Offline acceptance for usage events in the run store (spec 009 A3)."""

import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import openai
from isolation_helpers import new_runtime
from strands import tool
from test_run_integration import WorkflowModel, simple_agent

from runtime.execution import completion


@tool
def get_prices(symbol: str) -> str:
    """Return prices."""
    raise ValueError("offline")


class FlakyModel(WorkflowModel):
    """Fails its first call with a provider error, then follows the workflow."""

    async def stream(self, *args, **kwargs):
        if not self.calls:
            self.calls.append("failed")
            request = httpx.Request("POST", "http://localhost/v1")
            raise openai.APIError("stream", request, body=None)
        async for event in super().stream(*args, **kwargs):
            yield event


class UsageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.runtime = new_runtime(Path(temporary.name))

    def events(self, kind):
        with closing(sqlite3.connect(self.runtime.context.database_path)) as db:
            rows = db.execute(
                "SELECT details FROM events WHERE kind=? ORDER BY sequence", (kind,)
            )
            return [json.loads(row[0]) for row in rows]

    async def test_every_model_attempt_and_tool_call_is_recorded(self):
        agent = simple_agent(self.runtime)
        agent.model = FlakyModel("market_analyst")
        agent.tool_registry.process_tools([get_prices])
        with patch("runtime.execution.agent.asyncio.sleep", new=AsyncMock()):
            await agent.invoke_async("Analyze")
        usage = self.events("usage")
        self.assertEqual(
            [
                (e["attempt"], e["input_tokens"], e["output_tokens"], e["error"])
                for e in usage
            ],
            [(1, None, None, "APIError"), (2, 1, 1, None), (1, 1, 1, None)],
        )
        [call] = self.events("tool")
        self.assertEqual((call["tool"], call["failed"]), ("get_prices", True))
        self.assertEqual(
            {(e["agent_id"], e["invocation_id"]) for e in usage},
            {("market_analyst", call["invocation_id"])},
        )
        self.assertEqual(agent.trace_attributes["run.id"], self.runtime.context.run_id)

    async def test_a_reflection_call_is_recorded(self):
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Lesson"))],
            usage=SimpleNamespace(
                prompt_tokens=30,
                completion_tokens=5,
                prompt_tokens_details=SimpleNamespace(cached_tokens=10),
            ),
        )
        with patch.object(completion, "AsyncOpenAI") as client:
            session = client.return_value.__aenter__.return_value
            session.chat.completions.create = AsyncMock(
                side_effect=(TimeoutError(), response)
            )
            with self.assertRaises(TimeoutError):
                await completion.complete(
                    self.runtime, "trader", "TRADERS", "Reflect", 1
                )
            await completion.complete(self.runtime, "trader", "TRADERS", "Reflect", 2)
        [failed, event] = self.events("usage")
        self.assertEqual(
            [event[k] for k in ("agent_id", "attempt", "input_tokens")]
            + [event[k] for k in ("output_tokens", "cached_tokens")],
            ["trader", 2, 30, 5, 10],
        )
        self.assertEqual(
            (failed["input_tokens"], failed["error"]), (None, "TimeoutError")
        )


if __name__ == "__main__":
    unittest.main()
