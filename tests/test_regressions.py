"""Offline regression tests; run with python -m unittest discover -s tests."""

import runpy
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from isolation_helpers import (
    complete_manager_fixture,
    fixture_replace,
    new_runtime,
    unit_agent,
)

ROOT = Path(__file__).resolve().parents[1]


class State(dict):
    def set(self, key, value):
        self[key] = value


class HookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runtime = new_runtime(Path(self.temp.name))
        self.data = {
            "ticker": "AAPL",
            "current_date": "2025-08-01",
            "fundamentals_analyst_report": 'Original fundamentals {"value": 1}',
            "market_analyst_report": "Original market",
            "news_analyst_report": "Original news",
            "bear_researcher_report": "Original bear",
            "bull_researcher_report": "Original bull",
            "research_manager_report": "Original research",
            "trader_investment_plan": "Original trade",
        }
        self.save_data()

    def save_data(self):
        fixture_replace(self.runtime, self.data)

    def make_hook(self, folder):
        cls = runpy.run_path(str(ROOT / folder / "hook.py"))["SharedDocument"]
        hook = cls(
            runtime=self.runtime, memory=Mock(search_memories=Mock(return_value=[]))
        )
        agent = unit_agent(self.runtime, hook.spec.agent_id)
        agent.system_prompt = (ROOT / folder / "prompt.txt").read_text(encoding="utf-8")
        agent.messages = [{"role": "user", "content": [{"text": "Analyze"}]}]
        return hook, SimpleNamespace(agent=agent)

    def test_all_hooks_render_fresh_state_on_repeated_invocations(self):
        for path in sorted((ROOT / "agents").rglob("hook.py")):
            with self.subTest(hook=str(path.relative_to(ROOT))):
                hook, event = self.make_hook(path.parent.relative_to(ROOT))
                template = event.agent.system_prompt
                hook.get_shared_document(event)
                hook.add_prompt_arguments(event)
                self.data["market_analyst_report"] = 'Updated market {"value": 2}'
                self.data["bear_researcher_report"] = "Updated bear"
                # Identity is immutable; updated reports must still refresh.
                self.save_data()
                hook.get_shared_document(event)
                hook.add_prompt_arguments(event)
                self.assertEqual(event.agent.state["system_prompt"], template)
                if "{market_analyst_report}" in template:
                    self.assertIn(
                        self.data["market_analyst_report"], event.agent.system_prompt
                    )
                if "{bear_researcher_report}" in template:
                    self.assertIn("Updated bear", event.agent.system_prompt)
                if "{ticker}" in template:
                    self.assertIn("AAPL", event.agent.system_prompt)

    def test_research_report_reaches_trader(self):
        hook, event = self.make_hook(Path("agents/researchers/manager"))
        hook.get_shared_document(event)
        event.agent.messages = [
            {"role": "assistant", "content": [{"text": "Buy ten shares"}]}
        ]
        event.result = SimpleNamespace(
            stop_reason="end_turn",
            structured_output=None,
            message=event.agent.messages[-1],
        )
        complete_manager_fixture(hook, event.agent)
        hook.save_shared_document(event)
        trader, event = self.make_hook(Path("agents/traders/trader"))
        trader.get_shared_document(event)
        trader.add_prompt_arguments(event)
        self.assertIn(
            "Proposed Investment Plan: Buy ten shares", event.agent.system_prompt
        )
        self.assertIn("Buy ten shares", trader.memory.search_memories.call_args.args[0])

    def test_tool_result_turns_and_model_retries_do_not_advance_rounds(self):
        for folder in ("agents/researchers/manager", "agents/risk_mgt/risk_manager"):
            with self.subTest(manager=folder):
                hook, event = self.make_hook(Path(folder))
                hook.get_shared_document(event)
                event.agent.messages = [
                    {
                        "content": [
                            {
                                "toolResult": {
                                    "toolUseId": "unrelated",
                                    "status": "success",
                                }
                            }
                        ]
                    }
                ]
                hook.prepare_model_call(event)
                hook.prepare_model_call(event)
                self.assertEqual(event.agent.state["debate_rounds"], 0)
                self.assertIn("Number of Debate Rounds: 0", event.agent.system_prompt)

    def test_manager_refreshes_research_reports_between_tool_turns(self):
        hook, event = self.make_hook(Path("agents/researchers/manager"))
        hook.get_shared_document(event)
        self.data["bear_researcher_report"] = "Latest rebuttal"
        self.save_data()
        hook.add_prompt_arguments(event)
        self.assertIn("Latest rebuttal", event.agent.system_prompt)


class WorkspaceTests(unittest.TestCase):
    def test_every_workspace_member_exists(self):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text())
        for member in config["tool"]["uv"]["workspace"]["members"]:
            self.assertTrue((ROOT / member / "pyproject.toml").is_file(), member)


if __name__ == "__main__":
    unittest.main()
