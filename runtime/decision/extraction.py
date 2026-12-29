"""Typed evidence from an agent that calls the four analysts (spec 009 DL-009)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from strands.hooks import BeforeToolCallEvent

from agents.hooks.contracts import ContractError
from runtime.decision.contracts import Evidence
from runtime.decision.structured import MODEL_CALLS, structured

if TYPE_CHECKING:
    from strands.types.tools import AgentTool

    from runtime.execution.lifecycle import RunRuntime

PROMPT = (Path(__file__).parent / "extraction_prompt.txt").read_text(encoding="utf-8")
REPORT_KEYS = (
    "fundamentals_analyst_report",
    "market_analyst_report",
    "news_analyst_report",
    "social_analyst_report",
)


async def gather_evidence(
    runtime: RunRuntime, analysts: Sequence[AgentTool]
) -> Evidence:
    def check_order(event: BeforeToolCallEvent) -> None:
        state = runtime.store.read_snapshot().values
        missing = [key for key in REPORT_KEYS if not state.get(key)]
        if event.tool_use["name"] != Evidence.__name__:
            if not missing:
                event.cancel_tool = "All reports are saved. Return the evidence."
        elif missing:
            event.cancel_tool = (
                f"Call the analysts first. Missing: {', '.join(missing)}"
            )

    evidence = await structured(
        runtime,
        "evidence_orchestrator",
        Evidence,
        PROMPT.format(ticker=runtime.context.ticker, date=runtime.context.current_date),
        tools=analysts,
        hooks=[check_order],
        turns=len(analysts) + MODEL_CALLS,
    )
    if evidence is None:
        raise ContractError("The orchestrator returned no valid evidence")
    return evidence
