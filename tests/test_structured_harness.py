"""Offline acceptance for configuration A2, the structured harness (spec 009 A2)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from isolation_helpers import study_options

from runtime.core.context import RunConfig
from runtime.core.errors import InvalidRunConfig
from runtime.decision.contracts import PolicyLimits
from runtime.execution.lifecycle import create_run

LIMITS = PolicyLimits(max_volatility=0.5, max_misses=2)


class StructuredHarnessTests(unittest.IsolatedAsyncioTestCase):
    def config(self, **options):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        options = (
            study_options() | {"output_root": root, "memory_mode": "OFF"} | options
        )
        return RunConfig("AAPL", "2025-08-01", **options)

    def test_an_a2_run_records_its_policy_limits(self):
        runtime = create_run(self.config(configuration="A2", policy_limits=LIMITS))
        recorded = runtime.store.inspect()["config"]["policy_limits"]
        self.assertEqual(recorded, LIMITS.model_dump())
        for options in ({"configuration": "A2"}, {"policy_limits": LIMITS}):
            with self.assertRaises(InvalidRunConfig):
                self.config(**options)


if __name__ == "__main__":
    unittest.main()
