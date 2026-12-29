"""Select this agent's lifecycle contract and keep evidence after the reports."""

from __future__ import annotations

from typing import TYPE_CHECKING

from strands.hooks import BeforeToolCallEvent, HookRegistry

from agents.hooks.lifecycle import AgentLifecycleHooks
from agents.hooks.specs import AGENT_SPECS, ANALYST_REPORTS
from runtime.decision.contracts import Evidence

if TYPE_CHECKING:
    from runtime.core.types import MemoryService
    from runtime.execution.lifecycle import RunRuntime


class SharedDocument(AgentLifecycleHooks):
    def __init__(
        self, *, runtime: RunRuntime, memory: MemoryService | None = None
    ) -> None:
        super().__init__(
            AGENT_SPECS["evidence_orchestrator"], runtime=runtime, memory=memory
        )

    def register_hooks(self, registry: HookRegistry) -> None:
        super().register_hooks(registry)
        registry.add_callback(BeforeToolCallEvent, self._check_order)

    def missing_reports(self) -> list[str]:
        state = self.store.read_snapshot().values
        return [field.name for field in ANALYST_REPORTS if not state.get(field.name)]

    def _check_order(self, event: BeforeToolCallEvent) -> None:
        missing = self.missing_reports()
        if event.tool_use["name"] != Evidence.__name__:
            if not missing:
                event.cancel_tool = "All reports are saved. Return the evidence."
        elif missing:
            event.cancel_tool = (
                f"Call the analysts first. Missing: {', '.join(missing)}"
            )
