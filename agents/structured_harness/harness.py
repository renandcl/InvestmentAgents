"""Configuration A2: an orchestrator of analysts, then evidence, decision and policy (spec 009)."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING

from strands.agent import AgentResult
from strands.telemetry.metrics import EventLoopMetrics

from agents.evidence_orchestrator.agent import EvidenceOrchestrator
from runtime.core.telemetry import step
from runtime.decision.policy import PolicyEngine
from runtime.decision.provider import decide
from runtime.decision.risk import risk_metrics
from runtime.providers.dataset import FrozenCopy
from runtime.store.artifacts import collect_misses

if TYPE_CHECKING:
    from runtime.decision.contracts import Decision, Evidence, RiskMetrics
    from runtime.execution.lifecycle import RunRuntime


def commit_decision(
    runtime: RunRuntime,
    evidence: Evidence,
    risk: RiskMetrics,
    decision: Decision | None,
) -> AgentResult:
    limits = runtime.config.policy_limits
    results = {
        "risk": risk.model_dump(),
        "decision": decision and decision.model_dump(),
    }
    inputs = results | {"limits": limits.model_dump()}
    with step(runtime.context.run_id, "policy", inputs) as outputs:
        outcome = PolicyEngine(limits).evaluate(decision, risk)
        outputs |= asdict(outcome)
    runtime.store.commit_results(
        results | {"evidence": evidence.model_dump(), "outcome": asdict(outcome)}
    )
    text = {"role": "assistant", "content": [{"text": outcome.label}]}
    return AgentResult("end_turn", text, EventLoopMetrics(), {})


class StructuredHarness:
    def __init__(self, *, runtime: RunRuntime) -> None:
        self.runtime = runtime
        self.orchestrator = EvidenceOrchestrator(runtime=runtime)

    async def invoke_async(self, message: str) -> AgentResult:
        runtime = self.runtime
        evidence = await self.orchestrator.gather(message)
        copy = FrozenCopy.open(runtime.dataset, runtime.context.path("cache"))
        risk = risk_metrics(copy, collect_misses(runtime.context)["misses"])
        decision = await decide(runtime, evidence, risk)
        return commit_decision(runtime, evidence, risk, decision)
