from __future__ import annotations

import os
from typing import TYPE_CHECKING

from strands.models.openai import OpenAIModel

from agents.analysts.fundamentals_analyst.agent import FundamentalsAnalyst
from agents.analysts.market_analyst.agent import MarketAnalyst
from agents.analysts.news_analyst.agent import NewsAnalyst
from agents.analysts.social_media.agent import SocialMediaAnalyst
from agents.evidence_orchestrator.hook import SharedDocument
from agents.hooks.contracts import ContractError
from runtime.decision.contracts import Evidence
from runtime.execution.agent import RunAgent as Agent
from runtime.execution.agent import require_runtime

if TYPE_CHECKING:
    from runtime.execution.lifecycle import RunRuntime

TURNS = 6


class EvidenceOrchestrator(Agent):
    """Configuration A2: calls the four analysts and types their evidence (spec 009 DL-009)."""

    def __init__(self, *, runtime: RunRuntime) -> None:
        self.runtime = require_runtime(runtime)
        self._init_system_prompt()
        self._init_model()
        self._init_tools()
        self._init_session_manager()
        self._init_hooks()

        super().__init__(
            runtime=self.runtime,
            name="EvidenceOrchestrator",
            agent_id="evidence_orchestrator",
            description="Calls the four analysts and turns their reports into typed evidence.",
            system_prompt=self.system_prompt,
            tools=self.tools,
            model=self.model,
            session_manager=self.session_manager,
            hooks=self.hooks,
            structured_output_model=Evidence,
        )

    def _init_system_prompt(self) -> None:
        with open(
            os.path.join(os.path.dirname(__file__), "prompt.txt"), "r", encoding="utf-8"
        ) as f:
            self.system_prompt = f.read()

    def _init_model(self) -> None:
        settings = self.runtime.config.model_for("INVESTMENT_MANAGER")
        self.model = OpenAIModel(
            client_args=settings.client_args,
            model_id=settings.model_id,
            params=settings.params,
        )

    def _init_tools(self) -> None:
        runtime = self.runtime
        self.tools = [
            FundamentalsAnalyst(runtime=runtime).get_fundamentals_analyst_insights,
            MarketAnalyst(runtime=runtime).get_market_analyst_insights,
            NewsAnalyst(runtime=runtime).get_news_analyst_insights,
            SocialMediaAnalyst(runtime=runtime).get_social_media_analyst_insights,
        ]

    def _init_session_manager(self) -> None:
        self.session_manager = self.runtime.session_for("evidence_orchestrator")

    def _init_hooks(self) -> None:
        self.lifecycle_hooks = SharedDocument(runtime=self.runtime)
        self.hooks = [self.lifecycle_hooks]

    async def gather(self, message: str) -> Evidence:
        result = await self.invoke_async(message, limits={"turns": TURNS})
        # Strands also accepts evidence as text, which no tool hook sees.
        if result.structured_output is None or self.lifecycle_hooks.missing_reports():
            raise ContractError("The orchestrator returned no valid evidence")
        return result.structured_output
