"""Offline acceptance for the LLM decision provider (spec 009 DL-011)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from isolation_helpers import new_runtime
from test_decision import RISK, SIGNAL, SOURCES

from runtime.decision.contracts import Evidence, Probabilities
from runtime.decision.provider import decide


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_most_probable_action_is_taken_and_a_tie_is_hold(self):
        evidence = Evidence(**dict.fromkeys(SOURCES, SIGNAL))
        replies = [
            Probabilities(BUY=0.7, HOLD=0.2, SELL=0.1),
            Probabilities(BUY=0.4, HOLD=0.2, SELL=0.4),
            None,
        ]
        with (
            TemporaryDirectory() as temporary,
            patch(
                "runtime.decision.provider.structured", AsyncMock(side_effect=replies)
            ),
        ):
            runtime = new_runtime(Path(temporary))
            stated, tied, refused = [
                await decide(runtime, evidence, RISK) for _ in replies
            ]
        self.assertEqual((stated.action, stated.confidence), ("BUY", 0.7))
        self.assertEqual((tied.action, tied.confidence), ("HOLD", 0.4))
        self.assertIsNone(refused)


if __name__ == "__main__":
    unittest.main()
