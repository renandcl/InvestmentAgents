"""The ready-made decision model of A3 and A3T (spec 009 DL-014, DL-015)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from runtime.core.telemetry import step
from runtime.decision.contracts import Action, Probabilities
from runtime.decision.provider import PROMPT, most_probable

if TYPE_CHECKING:
    from strands.decisions import DecisionModel

    from runtime.decision.contracts import Decision, Evidence, RiskMetrics
    from runtime.execution.lifecycle import RunRuntime

QUESTION = (
    PROMPT.partition("Give the probability")[0] + "Which action is the right one?"
)


async def ask(
    runtime: RunRuntime,
    model: DecisionModel,
    evidence: Evidence,
    risk: RiskMetrics,
    question: str = QUESTION,
) -> Decision:
    state = {"signals": evidence.model_dump(), "risk": risk.model_dump()}
    questions = {
        "action": {
            "question": question,
            "choices": [action.value for action in Action],
            "uncertainty": False,
        }
    }
    inputs = {"state": state, "questions": questions}
    with step(runtime.context.run_id, "decision_model", inputs) as outputs:
        result = await model.ask(json.dumps(state), questions)
        metadata = result.metadata
        outputs |= {"model": metadata.model_id} | metadata.probabilities["action"]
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
