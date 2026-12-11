"""Offline acceptance for the REFLECT memory style (spec 010 RM-001, RM-002, RM-006)."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

from isolation_helpers import study_options
from test_long_term_memory import completed_source
from test_run_store import publish

from agents.traders.trader.hook import SharedDocument
from runtime.core.context import MemoryStyle, RunConfig
from runtime.execution.lifecycle import RunRuntime, create_run
from runtime.memory.snapshots import load_seeds

REAL_POPEN = subprocess.Popen


def offline_worker(command: list[str], **options: Any) -> subprocess.Popen[str]:
    script = "import runpy; runpy.run_path('tests/offline_memory_worker.py', run_name='__main__')"
    return REAL_POPEN(command[:2] + ["-c", script] + command[4:], **options)


def reflect_run(root: Path, date: str) -> RunRuntime:
    return create_run(
        RunConfig(
            "AAPL",
            date,
            output_root=root,
            memory_style=MemoryStyle.REFLECT,
            **study_options("AAPL", date),
        )
    )


class ReflectionMemoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_reflect_runs_neither_extract_nor_seed_from_extract_runs(self) -> None:
        completed_source(self.root, "2026-01-01")
        runtime = reflect_run(self.root, "2026-02-01")
        self.assertEqual(load_seeds(runtime, "trader").sources, [])
        runtime.store.transition("CREATED", "RUNNING")
        memory = Mock()
        SharedDocument(runtime=runtime, memory=memory).store_memory("plan", {})
        memory.add_memory.assert_not_called()

    def test_runs_recorded_before_memory_styles_seed_extract_runs(self) -> None:
        source = completed_source(self.root, "2026-01-01")
        with sqlite3.connect(source.context.path("run.sqlite3")) as db:
            db.execute(
                "UPDATE run SET config=json_remove(config,'$.memory_style')"
                " WHERE singleton=1"
            )
        runtime = create_run(
            RunConfig(
                "AAPL",
                "2026-02-01",
                output_root=self.root,
                **study_options("AAPL", "2026-02-01"),
            )
        )
        self.assertEqual(len(load_seeds(runtime, "trader").sources), 1)

    async def test_lessons_are_stored_verbatim_under_their_own_date(self) -> None:
        class LessonAgent:
            def __init__(self, *, runtime: RunRuntime) -> None:
                self.runtime = runtime

            async def invoke_async(self, message: str) -> SimpleNamespace:
                self.runtime.memory_for("trader").add_lesson(
                    "AAPL 2026-01-02 | lesson", "AAPL", "2026-01-02"
                )
                publish(self.runtime.store, "investment_manager", "decision")
                return SimpleNamespace(stop_reason="end_turn")

        with patch(
            "runtime.memory.client.subprocess.Popen", side_effect=offline_worker
        ):
            runtime = reflect_run(self.root, "2026-01-16")
            await runtime.execute(LessonAgent, "go", "investment_manager_report")
        exported = json.loads(
            runtime.context.path("memory", "trader", "long_term.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            exported["memories"],
            [{"memory": "AAPL 2026-01-02 | lesson", "analysis_date": "2026-01-02"}],
        )


if __name__ == "__main__":
    unittest.main()
