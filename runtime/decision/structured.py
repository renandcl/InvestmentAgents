"""A model reply as a typed contract, through Strands structured output (spec 009)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from strands import Agent
from strands.models.openai import OpenAIModel
from strands.types.exceptions import StructuredOutputException

from runtime.decision.contracts import Contract
from runtime.execution.agent import ProviderRetryStrategy
from runtime.execution.usage import UsageRecorder

if TYPE_CHECKING:
    from collections.abc import Sequence

    from strands.tools.decorator import DecoratedFunctionTool

    from runtime.execution.lifecycle import RunRuntime

MODEL_CALLS = 2


async def structured[T: Contract](
    runtime: RunRuntime,
    agent_id: str,
    contract: type[T],
    prompt: str,
    tools: Sequence[DecoratedFunctionTool] = (),
    turns: int = MODEL_CALLS,
) -> T | None:
    """Return the validated tool call, or None when the turns end without one."""
    settings = runtime.config.model_for("INVESTMENT_MANAGER")
    retry = ProviderRetryStrategy()
    agent = Agent(
        agent_id=agent_id,
        model=OpenAIModel(
            client_args=settings.client_args,
            model_id=settings.model_id,
            params=settings.params,
        ),
        structured_output_model=contract,
        tools=list(tools),
        retry_strategy=retry,
        callback_handler=None,
        trace_attributes={"run.id": runtime.context.run_id},
    )
    # Added last: after-call hooks run in reverse, so this precedes the retry.
    agent.hooks.add_hook(UsageRecorder(runtime.store, retry))
    try:
        result = await agent.invoke_async(
            prompt,
            invocation_state={"invocation_id": uuid4().hex},
            limits={"turns": turns},
        )
    except StructuredOutputException:
        return None
    return result.structured_output
