"""Offline acceptance for binding runs to a frozen study dataset (spec 006)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from isolation_helpers import write_dataset
from test_run_store import publish

from runtime.core.context import MemoryMode, RunConfig
from runtime.execution.lifecycle import create_run
from runtime.providers.dataset import (
    DatasetBinding,
    DatasetMismatch,
    FrozenCopy,
    resolve_copy,
)
from runtime.providers.timecut import format_instant

PRICES = {
    "records": [
        {
            "id": "2026-01-08",
            "public_at": "2026-01-09T04:59:59Z",
            "source": "prices",
            "payload": {"Close": 1.0},
        }
    ]
}


class StudyDatasetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.datasets = self.root / "datasets"
        self.digest = write_dataset(
            self.datasets, "study", [("AAPL", "2026-01-09")], [("prices.json", PRICES)]
        )

    def config(self, date="2026-01-09", digest=None):
        return RunConfig(
            "AAPL",
            date,
            output_root=self.root / "runs",
            memory_mode=MemoryMode.OFF,
            dataset_id="study",
            dataset_hash=digest or self.digest,
            dataset_root=self.datasets,
        )

    def test_refused_dataset_fails_before_a_run_exists(self):
        purged = self.datasets / "study" / "purged.json"
        for config, marker in (
            (self.config(digest="0" * 64), None),
            (self.config(date="2026-01-16"), None),
            (self.config(), purged),
        ):
            if marker:
                marker.write_text("{}", encoding="utf-8")
            with self.assertRaises(DatasetMismatch):
                create_run(config)
            self.assertFalse((self.root / "runs").exists())

    def test_copy_serves_verified_records_and_logs_misses(self):
        binding = resolve_copy(self.config())
        self.assertEqual(
            DatasetBinding.from_environment(binding.environment()), binding
        )
        copy = FrozenCopy.open(binding, self.root)
        self.assertEqual([r.id for r in copy.records("prices")], ["2026-01-08"])
        text = copy.miss("get_yfin_market_data", {"symbol": "MSFT"}, "other_ticker")
        self.assertIn("other_ticker", text)
        line = json.loads((self.root / "misses.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(
            (line["tool"], line["arguments"], line["reason"]),
            ("get_yfin_market_data", {"symbol": "MSFT"}, "other_ticker"),
        )
        (copy.folder / "prices.json").write_text('{"records": []}', encoding="utf-8")
        with self.assertRaises(DatasetMismatch):
            FrozenCopy.open(binding, self.root)

    async def test_run_records_dataset_and_commits_misses(self):
        runtime = create_run(self.config())

        class Agent:
            def __init__(self, *, runtime):
                self.runtime = runtime

            async def invoke_async(self, message):
                cache = self.runtime.context.path("cache", "yfin-market-data-server")
                cache.mkdir(parents=True)
                FrozenCopy.open(self.runtime.dataset, cache).miss(
                    "get_yfin_market_data", {}, "after_cutoff"
                )
                publish(self.runtime.store, "investment_manager", message)
                return SimpleNamespace(stop_reason="end_turn")

        await runtime.execute(Agent, "decision", "investment_manager_report")
        record = runtime.store.inspect()
        config = record["config"]
        self.assertEqual(
            (config["dataset_id"], config["dataset_hash"], config["cutoff"]),
            ("study", self.digest, format_instant(runtime.dataset.cutoff)),
        )
        self.assertEqual(set(config["memory_model_ids"]), {"llm", "embedding"})
        self.assertIn("misses", {item["kind"] for item in record["artifacts"]})
        misses = json.loads(runtime.context.path("misses.json").read_text("utf-8"))
        self.assertEqual(
            [(m["provider"], m["reason"]) for m in misses["misses"]],
            [("yfin-market-data-server", "after_cutoff")],
        )


if __name__ == "__main__":
    unittest.main()
