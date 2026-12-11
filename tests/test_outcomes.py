"""Offline acceptance for point-in-time decision outcomes (spec 010 A2)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime.providers.dataset import DatasetMismatch
from runtime.providers.outcomes import load_outcome
from runtime.store.artifacts import hash_file

ROWS = [
    {
        "ticker": ticker,
        "date": "2026-03-06",
        "execution_date": "2026-03-06",
        "execution_close": 100.0,
        "exit_date": "2026-03-13",
        "exit_close": close,
    }
    for ticker, close in (("AAPL", 103.0), ("MSFT", 99.0))
]


class OutcomeTests(unittest.TestCase):
    def test_outcome_is_refused_until_its_exit_close_precedes_the_target(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            scoring = root / "scoring" / "study" / "scoring.json"
            scoring.parent.mkdir(parents=True)
            scoring.write_text(json.dumps(ROWS), encoding="utf-8")
            dataset = root / "datasets" / "study"
            dataset.mkdir(parents=True)
            manifest = dataset / "manifest.json"
            manifest.write_text(
                json.dumps({"scoring": {"scoring.json": hash_file(scoring)}}),
                encoding="utf-8",
            )
            digest = hash_file(manifest)

            for before in ("2026-03-06", "2026-03-13"):
                with self.assertRaises(DatasetMismatch):
                    load_outcome(dataset, digest, "AAPL", "2026-03-06", before)
            outcome = load_outcome(dataset, digest, "AAPL", "2026-03-06", "2026-03-20")
            self.assertAlmostEqual(outcome.excess_return, 0.02)


if __name__ == "__main__":
    unittest.main()
