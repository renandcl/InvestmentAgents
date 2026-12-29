"""Offline acceptance for the LLM decision provider (spec 009 DL-011)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from isolation_helpers import new_runtime
from test_decision import RISK, SIGNAL, SOURCES

from runtime.decision.contracts import Decision, Evidence, Probabilities
from runtime.decision.provider import LlmProvider

BUY = Probabilities(BUY=0.7, HOLD=0.2, SELL=0.1)
SELL = Probabilities(BUY=0.1, HOLD=0.0, SELL=0.9)


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def decide(self, *replies: Probabilities | None) -> Decision | None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        runtime = new_runtime(Path(temporary.name))
        evidence = Evidence(signals=dict.fromkeys(SOURCES, SIGNAL), report_hashes={})
        self.structured = AsyncMock(side_effect=replies)
        with patch("runtime.decision.provider.structured", self.structured):
            provider = LlmProvider(runtime, 7, 0.0, len(replies))
            return await provider.decide(evidence, RISK)

    async def test_one_reply_states_its_confidence(self):
        decision = await self.decide(BUY)
        self.assertEqual((decision.action, decision.confidence), ("BUY", 0.7))
        self.assertEqual(self.structured.await_args.kwargs["temperature"], 0.0)

    async def test_several_replies_vote_with_their_own_seeds(self):
        decision = await self.decide(BUY, SELL, SELL, SELL)
        self.assertEqual((decision.action, decision.confidence), ("SELL", 0.75))
        sent = [call.kwargs for call in self.structured.await_args_list]
        self.assertEqual([call["seed"] for call in sent], [7, 8, 9, 10])
        self.assertEqual({call["temperature"] for call in sent}, {1.0})

    async def test_a_refused_reply_gives_no_decision(self):
        self.assertIsNone(await self.decide(BUY, None))


if __name__ == "__main__":
    unittest.main()
