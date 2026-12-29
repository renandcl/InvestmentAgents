"""The ready-made decision models of A3 (spec 009 DL-014, DL-015)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from strands.decisions import HttpDecisionModel, TypeSafeDecisionModel

from runtime.decision.contracts import Action, Probabilities
from runtime.decision.provider import PROMPT, most_probable

if TYPE_CHECKING:
    from strands.decisions import DecisionModel

    from runtime.decision.contracts import Decision, Evidence, RiskMetrics
    from runtime.execution.lifecycle import RunRuntime

QUESTION = (
    PROMPT.partition("Give the probability")[0] + "Which action is the right one?"
)


def decision_model(name: str) -> DecisionModel:
    """A System One server's URL, such as Strands Decider's, or a Jev model ID."""
    if name.startswith("http"):
        return HttpDecisionModel(endpoint=name, timeout=600)
    return TypeSafeDecisionModel(model_id=name)


async def ask(
    runtime: RunRuntime, model: DecisionModel, evidence: Evidence, risk: RiskMetrics
) -> Decision:
    state = {"signals": evidence.model_dump(), "risk": risk.model_dump()}
    result = await model.ask(
        json.dumps(state),
        {
            "action": {
                "question": QUESTION,
                "choices": [action.value for action in Action],
                "uncertainty": False,
            }
        },
    )
    metadata = result.metadata
    usage = result.usage or {}
    runtime.store.record_usage(
        agent_id="decision_provider",
        invocation_id=None,
        attempt=1,
        model_id=metadata.model_id,
        service_tier="",
        input_tokens=usage.get("inputTokens"),
        output_tokens=usage.get("outputTokens"),
        cached_tokens=0,
        seconds=metadata.latency_ms / 1000,
    )
    return most_probable(
        Probabilities(**metadata.probabilities["action"]),
        f"{metadata.provider_name}:{metadata.model_id}",
    )
