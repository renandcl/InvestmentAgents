"""Model and tool call accounting in the run store (spec 009 DL-002)."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from strands.hooks import (
    AfterModelCallEvent,
    AfterToolCallEvent,
    BeforeModelCallEvent,
    HookProvider,
    HookRegistry,
)

if TYPE_CHECKING:
    from runtime.execution.agent import ProviderRetryStrategy
    from runtime.store import RunStore


class UsageRecorder(HookProvider):
    """Commits one event per model call attempt and one per tool call."""

    def __init__(self, store: RunStore, retry: ProviderRetryStrategy) -> None:
        self.store = store
        self.retry = retry
        self._started = 0.0

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeModelCallEvent, self.start_model_call)
        registry.add_callback(AfterModelCallEvent, self.record_model_call)
        registry.add_callback(AfterToolCallEvent, self.record_tool_call)

    def start_model_call(self, event: BeforeModelCallEvent) -> None:
        self._started = time.monotonic()

    def record_model_call(self, event: AfterModelCallEvent) -> None:
        config = event.agent.model.get_config()
        response = event.stop_response
        usage = response.message["metadata"]["usage"] if response else {}
        self.store.record_usage(
            agent_id=event.agent.agent_id,
            invocation_id=event.invocation_state["invocation_id"],
            attempt=self.retry.attempt,
            model_id=config["model_id"],
            service_tier=(config.get("params") or {}).get("service_tier", ""),
            input_tokens=usage.get("inputTokens"),
            output_tokens=usage.get("outputTokens"),
            cached_tokens=usage.get("cacheReadInputTokens", 0),
            seconds=time.monotonic() - self._started,
            error=type(event.exception).__name__ if event.exception else None,
        )

    def record_tool_call(self, event: AfterToolCallEvent) -> None:
        self.store.record_tool_call(
            agent_id=event.agent.agent_id,
            invocation_id=event.invocation_state["invocation_id"],
            tool=event.tool_use["name"],
            seconds=event.duration,
            failed=event.result["status"] == "error",
        )
