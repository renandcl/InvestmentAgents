"""Decision providers: evidence and risk metrics to a decision (spec 009 DL-011)."""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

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


class DecisionProvider(Protocol):
    async def decide(self, evidence: Evidence, risk: RiskMetrics) -> Decision | None:
        """Return the decision, or None when a reply fails its schema twice."""


def decision_from(probabilities: Probabilities, provider: str) -> Decision:
    """Take the most probable action; a tie at the top is HOLD."""
    shares = probabilities.model_dump()
    confidence = max(shares.values())
    top = [action for action, share in shares.items() if share == confidence]
    return Decision(
        action=top[0] if len(top) == 1 else Action.HOLD,
        probabilities=probabilities,
        confidence=confidence,
        provider=provider,
    )


@dataclass(frozen=True)
class LlmProvider:
    """The investment manager group's model, asked once or `samples` times."""

    runtime: RunRuntime
    seed: int
    temperature: float
    samples: int = 1

    async def decide(self, evidence: Evidence, risk: RiskMetrics) -> Decision | None:
        prompt = PROMPT.format(
            signals=evidence.signals.model_dump_json(indent=2),
            risk=risk.model_dump_json(indent=2),
        )
        temperature = self.temperature if self.samples == 1 else 1.0
        replies = await asyncio.gather(
            *(
                structured(
                    self.runtime,
                    "decision_provider",
                    Probabilities,
                    prompt,
                    seed=seed,
                    temperature=temperature,
                )
                for seed in range(self.seed, self.seed + self.samples)
            )
        )
        if None in replies:
            return None
        identity = f"llm:{self.runtime.config.model_for('INVESTMENT_MANAGER').model_id}"
        if self.samples == 1:
            return decision_from(replies[0], identity)
        votes = Counter(decision_from(reply, identity).action for reply in replies)
        shares = {action: votes[action] / self.samples for action in Action}
        return decision_from(Probabilities(**shares), identity)
