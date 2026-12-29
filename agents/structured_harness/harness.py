"""Configuration A2: an orchestrator of analysts, then evidence, decision and policy (spec 009)."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING

from strands.agent import AgentResult
from strands.telemetry.metrics import EventLoopMetrics

from agents.analysts.fundamentals_analyst.agent import FundamentalsAnalyst
from agents.analysts.market_analyst.agent import MarketAnalyst
from agents.analysts.news_analyst.agent import NewsAnalyst
from agents.analysts.social_media.agent import SocialMediaAnalyst
from runtime.decision.extraction import gather_evidence
from runtime.decision.policy import PolicyEngine
from runtime.decision.provider import decide
from runtime.decision.risk import risk_metrics
from runtime.providers.dataset import FrozenCopy
from runtime.store.artifacts import collect_misses

if TYPE_CHECKING:
    from strands.types.tools import AgentTool

    from runtime.execution.lifecycle import RunRuntime


def analyst_tools(runtime: RunRuntime) -> list[AgentTool]:
    return [
        FundamentalsAnalyst(runtime=runtime).get_fundamentals_analyst_insights,
        MarketAnalyst(runtime=runtime).get_market_analyst_insights,
        NewsAnalyst(runtime=runtime).get_news_analyst_insights,
        SocialMediaAnalyst(runtime=runtime).get_social_media_analyst_insights,
    ]


class StructuredHarness:
    def __init__(self, *, runtime: RunRuntime) -> None:
        self.runtime = runtime
        self.analysts = analyst_tools(runtime)

    async def invoke_async(self, message: str) -> AgentResult:
        runtime = self.runtime
        evidence = await gather_evidence(runtime, self.analysts)
        copy = FrozenCopy.open(runtime.dataset, runtime.context.path("cache"))
        risk = risk_metrics(copy, collect_misses(runtime.context)["misses"])
        decision = await decide(runtime, evidence, risk)
        outcome = PolicyEngine(runtime.config.policy_limits).evaluate(decision, risk)
        runtime.store.commit_results(
            {
                "evidence": evidence.model_dump(),
                "risk": risk.model_dump(),
                "decision": decision and decision.model_dump(),
                "outcome": asdict(outcome),
            }
        )
        text = {"role": "assistant", "content": [{"text": outcome.label}]}
        return AgentResult("end_turn", text, EventLoopMetrics(), {})
