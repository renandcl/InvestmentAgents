"""Configuration A2: analysts, then evidence, decision and policy (spec 009)."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from typing import TYPE_CHECKING

from agents.analysts.analysts_coordinator.agent import AnalystCoordinator
from agents.hooks.contracts import ContractError
from runtime.decision.extraction import REPORT_KEYS, extract_evidence
from runtime.decision.policy import PolicyEngine
from runtime.decision.provider import LlmProvider
from runtime.decision.risk import risk_metrics
from runtime.providers.dataset import FrozenCopy
from runtime.store.artifacts import collect_misses

if TYPE_CHECKING:
    from strands.agent import AgentResult

    from runtime.decision.contracts import Evidence, RiskMetrics
    from runtime.decision.provider import DecisionProvider
    from runtime.execution.lifecycle import RunRuntime


async def decide_and_commit(
    runtime: RunRuntime,
    evidence: Evidence,
    risk: RiskMetrics,
    provider: DecisionProvider,
) -> None:
    limits = runtime.config.decision.limits
    decision = await provider.decide(evidence, risk)
    outcome = PolicyEngine(limits).evaluate(decision, risk)
    policy_hash = hashlib.sha256(limits.model_dump_json().encode("utf-8")).hexdigest()
    runtime.store.commit_results(
        {
            "evidence": evidence.model_dump(),
            "risk": risk.model_dump(),
            "decision": decision and decision.model_dump(),
            "outcome": asdict(outcome) | {"policy_hash": policy_hash},
        }
    )


class StructuredHarness:
    def __init__(self, *, runtime: RunRuntime) -> None:
        self.runtime = runtime
        self.coordinator = AnalystCoordinator(runtime=runtime)

    async def invoke_async(self, message: str) -> AgentResult:
        result = await self.coordinator.invoke_async(message)
        runtime, settings = self.runtime, self.runtime.config.decision
        state = runtime.store.read_snapshot().values
        # The coordinator's model chooses which analysts to call.
        if missing := [key for key in REPORT_KEYS.values() if not state.get(key)]:
            raise ContractError(f"Missing analyst reports: {', '.join(missing)}")
        evidence = await extract_evidence(
            runtime, state, seed=settings.seed, temperature=settings.temperature
        )
        copy = FrozenCopy.open(runtime.dataset, runtime.context.path("cache"))
        risk = risk_metrics(copy, collect_misses(runtime.context)["misses"])
        provider = LlmProvider(
            runtime, settings.seed, settings.temperature, settings.confidence_samples
        )
        await decide_and_commit(runtime, evidence, risk, provider)
        return result
