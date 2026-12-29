"""A model reply constrained to a contract's JSON schema (spec 009 DL-009, DL-011)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from runtime.decision.contracts import Contract
from runtime.execution.completion import complete

if TYPE_CHECKING:
    from runtime.execution.lifecycle import RunRuntime

LOGGER = logging.getLogger(__name__)
ATTEMPTS = 2


async def structured[T: Contract](
    runtime: RunRuntime, agent_id: str, contract: type[T], prompt: str, **params: Any
) -> T | None:
    """Return the validated reply, or None when both attempts fail the contract."""
    schema = {"name": contract.__name__, "schema": contract.model_json_schema()}
    message = prompt
    for attempt in range(1, ATTEMPTS + 1):
        reply = await complete(
            runtime,
            agent_id,
            "INVESTMENT_MANAGER",
            message,
            attempt,
            response_format={"type": "json_schema", "json_schema": schema},
            **params,
        )
        try:
            return contract.model_validate_json(reply)
        except ValidationError as error:
            LOGGER.warning("%s reply %d refused: %s", agent_id, attempt, error)
            # At temperature 0 the same prompt would repeat the same reply.
            message = f"{prompt}\n\nYour previous reply was refused:\n{error}"
    return None
