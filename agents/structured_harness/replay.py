"""Configuration A3: another decision over A2's committed evidence (spec 009 DL-013)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

from agents.structured_harness.harness import decide_and_commit

if TYPE_CHECKING:
    from runtime.decision.provider import DecisionProvider
    from runtime.decision.source import CommittedRun
    from runtime.execution.lifecycle import RunRuntime


class ReplayHarness:
    def __init__(
        self, *, runtime: RunRuntime, source: CommittedRun, provider: DecisionProvider
    ) -> None:
        self.runtime = runtime
        self.source = source
        self.provider = provider

    async def invoke_async(self, message: str) -> SimpleNamespace:
        await decide_and_commit(
            self.runtime, self.source.evidence, self.source.risk, self.provider
        )
        return SimpleNamespace(stop_reason="end_turn")
