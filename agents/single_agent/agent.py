from __future__ import annotations

import os
from typing import TYPE_CHECKING

from strands.models.openai import OpenAIModel

from agents.single_agent.hook import SharedDocument
from runtime.core.context import Configuration
from runtime.execution.agent import RunAgent as Agent
from runtime.execution.agent import require_runtime
from runtime.execution.examples import run_example
from runtime.providers.mcp import start_mcp

if TYPE_CHECKING:
    from runtime.execution.lifecycle import RunRuntime

# The union of the four analysts' servers, in the coordinator's tool order.
PROVIDERS = (
    "yfin-market-data-server",
    "stockstats-market-data-server",
    "gdelt-news-data-server",
    "edgar-fundamentals-data-server",
    "reddit-news-data-server",
)


class SingleAgent(Agent):
    """Configuration A0: one agent holds the analysts' tools and decides alone."""

    def __init__(self, *, runtime: RunRuntime) -> None:
        self.runtime = require_runtime(runtime)
        self._init_system_prompt()
        self._init_model()
        self._init_mcps()
        self._init_tools()
        self._init_session_manager()
        self._init_hooks()

        super().__init__(
            runtime=self.runtime,
            name="SingleAgent",
            agent_id="single_agent",
            description="Gathers market, news, fundamentals and social sentiment evidence and makes the final decision alone.",
            system_prompt=self.system_prompt,
            tools=self.tools,
            model=self.model,
            session_manager=self.session_manager,
            hooks=self.hooks,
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

    def _init_mcps(self) -> None:
        self.mcp_clients = {
            provider: start_mcp(self.runtime, provider, env_file=False)
            for provider in PROVIDERS
        }

    def _init_session_manager(self) -> None:
        self.session_manager = self.runtime.session_for("single_agent")

    def _init_tools(self) -> None:
        self.tools = [
            tool
            for provider, client in self.mcp_clients.items()
            for tool in client.list_tools_sync()
            if provider != "reddit-news-data-server"
            or tool.tool_name == "get_reddit_sentiment"
        ]

    def _init_hooks(self) -> None:
        self.lifecycle_hooks = SharedDocument(
            runtime=self.runtime, memory=self.runtime.memory_for("single_agent")
        )
        self.hooks = [self.lifecycle_hooks]


if __name__ == "__main__":
    run_example(SingleAgent, "single_agent_report", configuration=Configuration.A0)
