"""The A2 agent that calls the four analysts and types their evidence (spec 009 DL-009)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from strands.hooks import BeforeToolCallEvent

from agents.analysts.fundamentals_analyst.agent import FundamentalsAnalyst
from agents.analysts.market_analyst.agent import MarketAnalyst
from agents.analysts.news_analyst.agent import NewsAnalyst
from agents.analysts.social_media.agent import SocialMediaAnalyst
from agents.hooks.contracts import ContractError
from runtime.decision.contracts import Evidence
from runtime.decision.structured import MODEL_CALLS, structured

if TYPE_CHECKING:
    from strands.types.tools import AgentTool

    from runtime.execution.lifecycle import RunRuntime

PROMPT = (Path(__file__).parent / "prompt.txt").read_text(encoding="utf-8")
REPORT_KEYS = (
    "fundamentals_analyst_report",
    "market_analyst_report",
    "news_analyst_report",
    "social_analyst_report",
)


def analyst_tools(runtime: RunRuntime) -> list[AgentTool]:
    return [
        FundamentalsAnalyst(runtime=runtime).get_fundamentals_analyst_insights,
        MarketAnalyst(runtime=runtime).get_market_analyst_insights,
        NewsAnalyst(runtime=runtime).get_news_analyst_insights,
        SocialMediaAnalyst(runtime=runtime).get_social_media_analyst_insights,
    ]


class EvidenceOrchestrator:
    def __init__(self, *, runtime: RunRuntime) -> None:
        self.runtime = runtime
        self.tools = analyst_tools(runtime)

    async def gather(self) -> Evidence:
        context = self.runtime.context
        evidence = await structured(
            self.runtime,
            "evidence_orchestrator",
            Evidence,
            PROMPT.format(ticker=context.ticker, date=context.current_date),
            tools=self.tools,
            hooks=[self._check_order],
            turns=len(self.tools) + MODEL_CALLS,
        )
        if evidence is None:
            raise ContractError("The orchestrator returned no valid evidence")
        return evidence

    def _check_order(self, event: BeforeToolCallEvent) -> None:
        state = self.runtime.store.read_snapshot().values
        missing = [key for key in REPORT_KEYS if not state.get(key)]
        if event.tool_use["name"] != Evidence.__name__:
            if not missing:
                event.cancel_tool = "All reports are saved. Return the evidence."
        elif missing:
            event.cancel_tool = (
                f"Call the analysts first. Missing: {', '.join(missing)}"
            )
