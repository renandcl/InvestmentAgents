"""Offline acceptance for the decision model of A3 (spec 009 A11, A12)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from isolation_helpers import new_runtime
from strands.decisions import TypeSafeDecisionModel
from test_decision import RISK, SIGNAL, SOURCES

from runtime.decision.contracts import Evidence
from runtime.decision.decision_model import ask


class DecisionModelTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_most_probable_choice_is_taken_without_ticker_or_date(self):
        shares = [
            {"BUY": 0.2, "HOLD": 0.1, "SELL": 0.7},
            {"BUY": 0.4, "HOLD": 0.2, "SELL": 0.4},
        ]
        requests = []

        def reply(request: httpx.Request) -> httpx.Response:
            answer = {
                "type": "choice",
                "choice": "SELL",
                "confidence": 0.4,
                "probabilities": shares[len(requests)],
            }
            requests.append(request.content.decode())
            body = {
                "model": "jev-1.14.0",
                "answers": {"action": answer},
                "usage": {"input_tokens": 90, "output_tokens": 1},
            }
            return httpx.Response(200, json=body)

        evidence = Evidence(**dict.fromkeys(SOURCES, SIGNAL))
        with TemporaryDirectory() as temporary:
            runtime = new_runtime(Path(temporary))
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(reply)
            ) as client:
                model = TypeSafeDecisionModel(
                    api_key="key",  # pragma: allowlist secret
                    model_id="jev-1.14.0",
                    http_client=client,
                )
                clear, tied = [
                    await ask(runtime, model, evidence, RISK) for _ in shares
                ]
        self.assertEqual((clear.action, clear.confidence), ("SELL", 0.7))
        self.assertEqual(clear.provider, "typesafe:jev-1.14.0")
        self.assertEqual(tied.action, "HOLD")
        question = json.loads(requests[0])["questions"]["action"]
        self.assertEqual(list(question["criteria"]), ["BUY", "HOLD", "SELL"])
        self.assertNotIn("AAPL", requests[0])
        self.assertNotIn("2025", requests[0])


if __name__ == "__main__":
    unittest.main()
