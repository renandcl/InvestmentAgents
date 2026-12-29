"""The LLM decision provider: evidence and risk to a decision (spec 009 DL-011)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from runtime.decision.contracts import (
    Action,
    Decision,
    Evidence,
    Probabilities,
    RiskMetrics,
)
from runtime.decision.structured import structured

if TYPE_CHECKING:
    from runtime.execution.lifecycle import RunRuntime

PROMPT = (Path(__file__).parent / "decision_prompt.txt").read_text(encoding="utf-8")


def most_probable(probabilities: Probabilities, provider: str) -> Decision:
    shares = probabilities.model_dump()
    confidence = max(shares.values())
    top = [action for action, share in shares.items() if share == confidence]
    return Decision(
        action=top[0] if len(top) == 1 else Action.HOLD,
        probabilities=probabilities,
        confidence=confidence,
        provider=provider,
    )


async def decide(
    runtime: RunRuntime, evidence: Evidence, risk: RiskMetrics
) -> Decision | None:
    """Take the most probable action, or None when the reply fails its schema twice."""
    probabilities = await structured(
        runtime, "decision_provider", Probabilities, decision_prompt(evidence, risk)
    )
    return llm_decision(runtime, probabilities)


def decision_prompt(evidence: Evidence, risk: RiskMetrics) -> str:
    return PROMPT.format(
        signals=evidence.model_dump_json(indent=2), risk=risk.model_dump_json(indent=2)
    )


def llm_decision(
    runtime: RunRuntime, probabilities: Probabilities | None
) -> Decision | None:
    if probabilities is None:
        return None
    return most_probable(
        probabilities,
        f"llm:{runtime.config.model_for('INVESTMENT_MANAGER').model_id}",
    )
