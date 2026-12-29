"""Offline acceptance for run-start reflection (spec 010 A4, A5)."""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from isolation_helpers import write_dataset
from test_reflection_memory import offline_worker
from test_run_store import publish

from runtime.core.context import Configuration, MemoryStyle, RunConfig
from runtime.execution.lifecycle import RunRuntime, create_run
from runtime.store.artifacts import hash_file

DATES = ("2026-01-02", "2026-01-09", "2026-01-16")
REFLECTION = (
    "Reasoning.\nSituation: Calm market.\nLesson: Size positions to conviction."
)


def study(root: Path) -> str:
    datasets = root / "datasets"
    write_dataset(datasets, "study", [(t, d) for t in ("AAPL", "MSFT") for d in DATES])
    rows = [
        {
            "ticker": ticker,
            "date": date,
            "execution_date": date,
            "execution_close": 100.0,
            "exit_date": exit_date,
            "exit_close": close,
        }
        for date, exit_date in zip(DATES, DATES[1:])
        for ticker, close in (("AAPL", 104.0), ("MSFT", 100.0))
    ]
    scoring = root / "scoring" / "study" / "scoring.json"
    scoring.parent.mkdir(parents=True)
    scoring.write_text(json.dumps(rows), encoding="utf-8")
    path = datasets / "study" / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["scoring"] = {"scoring.json": hash_file(scoring)}
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return hash_file(path)


class ReflectionRunTests(unittest.IsolatedAsyncioTestCase):
    async def chain(
        self,
        first_decision: str,
        replies: tuple[str, ...] = ("No closing lines.", REFLECTION),
        configuration: Configuration = Configuration.A1,
        last: Configuration | None = None,
    ) -> list[RunRuntime]:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        digest = study(root)
        interrupted = root / "runs" / uuid4().hex / "run.sqlite3"
        interrupted.parent.mkdir(parents=True)
        interrupted.write_bytes(b"")
        decisions = iter((first_decision, "HOLD", "SELL"))

        class Root:
            def __init__(self, *, runtime: RunRuntime) -> None:
                self.runtime = runtime

            async def invoke_async(self, message: str) -> SimpleNamespace:
                if self.runtime.config.configuration == Configuration.A0:
                    publish(self.runtime.store, "single_agent", next(decisions))
                else:
                    publish(self.runtime.store, "trader", "Plan")
                    publish(self.runtime.store, "investment_manager", next(decisions))
                return SimpleNamespace(stop_reason="end_turn")

        class TraderOnly(Root):
            async def invoke_async(self, message: str) -> SimpleNamespace:
                publish(self.runtime.store, "trader", "Plan")
                return SimpleNamespace(stop_reason="end_turn")

        runs = []
        self.complete = AsyncMock(side_effect=replies)
        with (
            patch("runtime.memory.client.subprocess.Popen", side_effect=offline_worker),
            patch("runtime.memory.reflection.complete", self.complete),
            # The offline worker plants a metadata-free record for other agents.
            patch.dict(
                "runtime.memory.reflection.REFLECTING_AGENTS",
                {
                    "trader": "TRADERS",
                    "risk_manager": "RISK_MANAGERS",
                    "single_agent": "INVESTMENT_MANAGER",
                },
                clear=True,
            ),
        ):
            # A later trader-only run for the first date; a lowercase chain.
            plan = [(DATES[0], "aapl", Root), (DATES[0], "aapl", TraderOnly)]
            plan += [(DATES[1], "aapl", Root), (DATES[2], "aapl", Root)]
            for date, ticker, factory in plan:
                runtime = create_run(
                    RunConfig(
                        ticker,
                        date,
                        output_root=root / "runs",
                        memory_style=MemoryStyle.REFLECT,
                        configuration=(
                            last if last and date == DATES[2] else configuration
                        ),
                        dataset_id="study",
                        dataset_hash=digest,
                        dataset_root=root / "datasets",
                    )
                )
                key = "trader_report" if factory is TraderOnly else None
                await runtime.execute(factory, "go", key or "investment_manager_report")
                if factory is Root:
                    runs.append(runtime)
        return runs

    def reflections(self, runtime: RunRuntime) -> list[dict[str, str]]:
        with closing(sqlite3.connect(runtime.context.database_path)) as db:
            rows = db.execute("SELECT details FROM events WHERE kind='reflection'")
            return [json.loads(row[0]) for row in rows]

    async def test_a_run_reflects_on_the_decision_two_dates_back(self) -> None:
        first, second, third = await self.chain("Final decision: BUY")
        self.assertEqual(self.reflections(second), [])
        events = self.reflections(third)
        self.assertEqual([event["agent_id"] for event in events], ["trader"])
        self.assertEqual(
            (events[0]["date"], events[0]["exit_date"], events[0]["grade"]),
            ("2026-01-02", "2026-01-09", "right"),
        )
        self.assertEqual(events[0]["reply"], REFLECTION)  # after one malformed reply
        snapshot = json.loads(
            third.context.path("memory", "trader", "long_term.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            snapshot["memories"],
            [
                {
                    "memory": "aapl 2026-01-02 | Calm market. | excess +2.00% | right"
                    " | lesson: Size positions to conviction.",
                    "analysis_date": "2026-01-02",
                }
            ],
        )

    async def test_an_a0_run_reflects_once_as_the_single_agent(self) -> None:
        runs = await self.chain("Final decision: BUY", configuration=Configuration.A0)
        events = self.reflections(runs[2])
        self.assertEqual([event["agent_id"] for event in events], ["single_agent"])
        self.assertIsNotNone(events[0]["lesson"])
        self.assertNotIn("None", self.complete.await_args.args[3])

    async def test_a_run_ignores_decisions_of_another_configuration(self) -> None:
        runs = await self.chain("Final decision: BUY", (), last=Configuration.A0)
        self.assertEqual(self.reflections(runs[2]), [])

    async def test_two_malformed_reflections_skip_the_lesson(self) -> None:
        runs = await self.chain("Final decision: BUY", ("No closing lines.",) * 2)
        events = self.reflections(runs[2])
        self.assertEqual([event["lesson"] for event in events], [None])
        self.assertEqual(runs[2].store.status(), "SUCCEEDED")

    async def test_an_unparsed_decision_gets_no_lesson(self) -> None:
        runs = await self.chain("I cannot help with that.")
        self.assertEqual(self.reflections(runs[2]), [])


if __name__ == "__main__":
    unittest.main()
