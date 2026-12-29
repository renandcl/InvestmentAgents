"""An agent that may consult the decision model before it decides (spec 009 DL-022, DL-023)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from strands import tool

from runtime.decision.contracts import Probabilities
from runtime.decision.decision_model import ask
from runtime.decision.provider import decision_prompt, llm_decision
from runtime.decision.structured import structured

if TYPE_CHECKING:
    from strands.decisions import DecisionModel

    from runtime.decision.contracts import Decision, Evidence, RiskMetrics
    from runtime.execution.lifecycle import RunRuntime

AGENT_ID = "decision_agent"
TURNS = 6
NOTE = """

You also have the tool ask_decision_model. It sends your question, with these signals and risk metrics, to a specialized decision model, which returns a probability for each action. You may use it or decide without it. The probabilities you give are your own."""


async def decide_with_tool(
    runtime: RunRuntime, model: DecisionModel, evidence: Evidence, risk: RiskMetrics
) -> Decision | None:
    consultations = []

    @tool
    async def ask_decision_model(question: str) -> str:
        """Ask a decision model which action is right, given the signals and risk metrics.

        Args:
            question: The question whose answer is BUY, HOLD or SELL.
        """
        try:
            answer = await ask(runtime, model, evidence, risk, question)
        except Exception as error:
            # The SDK would turn it into a tool result; a failed call must fail the run.
            runtime.record_invocation_failure(AGENT_ID, uuid4().hex, error)
            raise
        consultations.append({"question": question, "answer": answer.model_dump()})
        return answer.probabilities.model_dump_json()

    probabilities = await structured(
        runtime,
        AGENT_ID,
        Probabilities,
        decision_prompt(evidence, risk) + NOTE,
        tools=[ask_decision_model],
        turns=TURNS,
    )
    runtime.store.commit_results({"consultations": consultations})
    return llm_decision(runtime, probabilities)
