"""Offline acceptance for configuration A0, the single-agent control (spec 009 A13)."""

import io
import json
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from isolation_helpers import new_runtime, study_options
from strands import tool
from test_run_integration import WorkflowModel

import main
from agents.analysts.fundamentals_analyst.agent import FundamentalsAnalyst
from agents.analysts.market_analyst.agent import MarketAnalyst
from agents.analysts.news_analyst.agent import NewsAnalyst
from agents.analysts.social_media.agent import SocialMediaAnalyst
from agents.single_agent import agent as single_agent

SERVER_TOOLS = {
    "yfin-market-data-server": ("get_yfin_market_data",),
    "stockstats-market-data-server": ("get_stockstats_indicators_report",),
    "gdelt-news-data-server": ("get_gdelt_news",),
    "edgar-fundamentals-data-server": ("get_edgar_cashflow", "get_company_filings"),
    "reddit-news-data-server": ("get_reddit_sentiment", "get_reddit_posts"),
}


def offline_tool(name):
    @tool(name=name)
    def serve(query: str) -> str:
        """Return a frozen result."""
        return name

    return serve


def fake_mcp(transport):
    server = Path(transport().args[-1]).parent.name
    tools = [offline_tool(name) for name in SERVER_TOOLS[server]]
    return Mock(list_tools_sync=Mock(return_value=tools))


class SingleAgentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(
            patch("runtime.providers.mcp.stdio_client", side_effect=lambda p: p)
        )
        stack.enter_context(
            patch("runtime.providers.mcp.MCPClient", side_effect=fake_mcp)
        )

    def test_tools_are_the_union_of_the_four_analysts_tools(self):
        runtime = new_runtime(self.root)
        analysts = [
            analyst(runtime=runtime)
            for analyst in (
                MarketAnalyst,
                NewsAnalyst,
                FundamentalsAnalyst,
                SocialMediaAnalyst,
            )
        ]
        agent = single_agent.SingleAgent(runtime=runtime)
        self.assertEqual(
            sorted(tool.tool_name for tool in agent.tools),
            sorted({tool.tool_name for a in analysts for tool in a.tools}),
        )

    async def test_a0_runs_one_agent_and_commits_both_report_keys(self):
        calls = []
        with (
            patch.object(
                single_agent,
                "OpenAIModel",
                side_effect=lambda **_: WorkflowModel("single_agent", calls),
            ),
            patch("sys.stdout", new_callable=io.StringIO),
        ):
            result = await main.run_analysis(
                "AAPL",
                "2025-08-01",
                output_root=self.root / "runs",
                memory_mode="OFF",
                configuration="A0",
                **study_options(),
            )
        self.assertEqual(result.status, "SUCCEEDED")
        state = json.loads(result.state_path.read_text(encoding="utf-8"))
        self.assertEqual(
            state["single_agent_report"], state["investment_manager_report"]
        )
        # One model call per tool (six), then the decision: no other agent ran.
        self.assertEqual([agent_id for agent_id, _ in calls], ["single_agent"] * 7)
        self.assertEqual(
            [path.name for path in (result.run_root / "sessions").iterdir()],
            ["single_agent"],
        )
        report = result.report_path.read_text(encoding="utf-8")
        self.assertIn("## Single Agent Report", report)
        self.assertNotIn("## Investment Manager Report", report)
        self.assertFalse((result.run_root / "memory").exists())
        manifest = json.loads(
            (result.run_root / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["config"]["configuration"], "A0")


if __name__ == "__main__":
    unittest.main()
