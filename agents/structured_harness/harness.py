"""Configuration A2: analysts, then evidence, decision and policy (spec 009)."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import TYPE_CHECKING

from agents.analysts.fundamentals_analyst.agent import FundamentalsAnalyst
from agents.analysts.market_analyst.agent import MarketAnalyst
from agents.analysts.news_analyst.agent import NewsAnalyst
from agents.analysts.social_media.agent import SocialMediaAnalyst
from runtime.decision.extraction import extract_evidence
from runtime.decision.policy import PolicyEngine
from runtime.decision.provider import decide
from runtime.decision.risk import risk_metrics
from runtime.providers.dataset import FrozenCopy
from runtime.store.artifacts import collect_misses

if TYPE_CHECKING:
    from strands.agent import AgentResult

    from runtime.execution.lifecycle import RunRuntime

ANALYSTS = (FundamentalsAnalyst, MarketAnalyst, NewsAnalyst, SocialMediaAnalyst)


class StructuredHarness:
    def __init__(self, *, runtime: RunRuntime) -> None:
        self.runtime = runtime
        self.analysts = [analyst(runtime=runtime) for analyst in ANALYSTS]

    async def invoke_async(self, message: str) -> AgentResult:
        runtime = self.runtime
        async with asyncio.TaskGroup() as group:
            calls = [group.create_task(a.invoke_async(message)) for a in self.analysts]
        evidence = await extract_evidence(runtime, runtime.store.read_snapshot().values)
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
        return calls[-1].result()
