"""Offline acceptance for the evidence extraction call (spec 009 DL-009)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from isolation_helpers import new_runtime
from test_decision import SIGNAL, SOURCES

from runtime.decision.extraction import REPORT_KEYS, extract_evidence


class ExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_verdict_is_refused_and_the_second_reply_becomes_evidence(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        runtime = new_runtime(Path(temporary.name))
        reports = {key: f"{source} text" for source, key in REPORT_KEYS.items()}
        verdict = dict.fromkeys(SOURCES, SIGNAL | {"action": "BUY"})
        replies = [json.dumps(verdict), json.dumps(dict.fromkeys(SOURCES, SIGNAL))]
        with patch(
            "runtime.decision.structured.complete", AsyncMock(side_effect=replies)
        ) as complete:
            evidence = await extract_evidence(runtime, reports, temperature=0.0)
        self.assertEqual(evidence.signals.news.strength, 0.7)
        self.assertEqual(set(evidence.report_hashes), set(SOURCES))
        first, second = complete.await_args_list
        self.assertIn("social text", first.args[3])
        self.assertIn("previous reply was refused", second.args[3])
        self.assertEqual(second.kwargs["temperature"], 0.0)
        schema = json.dumps(second.kwargs["response_format"])
        self.assertNotIn("maximum", schema)


if __name__ == "__main__":
    unittest.main()
