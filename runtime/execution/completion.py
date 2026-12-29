"""One counted model call outside an agent loop (spec 009 DL-002)."""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any

from openai import AsyncOpenAI

if TYPE_CHECKING:
    from runtime.execution.lifecycle import RunRuntime

THINKING = re.compile(r"<think>.*?</think>", re.DOTALL)


async def complete(
    runtime: RunRuntime,
    agent_id: str,
    group: str,
    prompt: str,
    attempt: int,
    **params: Any,
) -> str:
    """Ask a group's model once, outside any agent, and commit the call's usage."""
    settings = runtime.config.model_for(group)
    started = time.monotonic()
    usage, error = None, None
    try:
        async with AsyncOpenAI(**settings.client_args) as client:
            response = await client.chat.completions.create(
                model=settings.model_id,
                messages=[{"role": "user", "content": prompt}],
                **settings.params,
                **params,
            )
        usage = response.usage
    except Exception as caught:
        error = type(caught).__name__
        raise
    finally:
        details = usage.prompt_tokens_details if usage else None
        runtime.store.record_usage(
            agent_id=agent_id,
            invocation_id=None,
            attempt=attempt,
            model_id=settings.model_id,
            service_tier=settings.service_tier,
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
            cached_tokens=(details.cached_tokens or 0) if details else 0,
            seconds=time.monotonic() - started,
            error=error,
        )
    return THINKING.sub("", response.choices[0].message.content or "")
