"""Model configuration must accept the blank values in .env.example."""

import asyncio
import importlib
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import openai
from isolation_helpers import study_options
from strands import Agent

from runtime.core.context import RunConfig
from runtime.execution.agent import ProviderRetryStrategy

ROOT = Path(__file__).resolve().parents[1]
GROUPS = ("ANALYSTS", "RESEARCHERS", "TRADERS", "RISK_MANAGERS", "INVESTMENT_MANAGER")


class ModelConfigurationTests(unittest.TestCase):
    def test_empty_replies_retry_until_the_attempts_run_out(self):
        strategy = ProviderRetryStrategy(max_attempts=2)
        thinking = {"reasoningContent": {"reasoningText": {"text": "Plan."}}}

        def reply(*content: dict) -> SimpleNamespace:
            message = {"role": "assistant", "content": list(content)}
            response = SimpleNamespace(message=message, stop_reason="end_turn")
            return SimpleNamespace(stop_response=response, exception=None, retry=False)

        empty, answered = reply(thinking), reply(thinking, {"text": "BUY"})
        with patch("asyncio.sleep", new=AsyncMock()):
            asyncio.run(strategy._handle_after_model_call(empty))
            asyncio.run(strategy._handle_after_model_call(answered))
            again = reply(thinking)
            asyncio.run(strategy._handle_after_model_call(again))
            last = reply()
            asyncio.run(strategy._handle_after_model_call(last))
        self.assertTrue(empty.retry)
        self.assertFalse(answered.retry)
        self.assertTrue(again.retry)
        self.assertFalse(last.retry)

    def test_provider_failures_retry_but_rejected_requests_do_not(self):
        request = httpx.Request("POST", "http://localhost:11434/v1/chat/completions")

        def status(code: int) -> openai.APIStatusError:
            response = httpx.Response(code, request=request)
            return openai.APIStatusError("failed", response=response, body=None)

        strategy = ProviderRetryStrategy()
        self.assertTrue(
            strategy.is_retryable(openai.APIError("stream", request, body=None))
        )
        self.assertTrue(strategy.is_retryable(status(500)))
        self.assertFalse(strategy.is_retryable(status(400)))

    def check_configuration(
        self, settings, expected_base, expected_key, expected_model, expected_params
    ):
        paths = sorted((ROOT / "agents").rglob("agent.py"))
        with patch.dict(os.environ, settings):
            for path in paths:
                name = ".".join(path.relative_to(ROOT).with_suffix("").parts)
                module = importlib.import_module(name)
                classes = [
                    cls
                    for cls in vars(module).values()
                    if isinstance(cls, type)
                    and issubclass(cls, Agent)
                    and cls.__module__ == name
                ]
                self.assertEqual(len(classes), 1)
                with (
                    self.subTest(agent=name),
                    patch.object(module, "OpenAIModel") as model,
                ):
                    instance = classes[0].__new__(classes[0])
                    instance.runtime = SimpleNamespace(
                        config=RunConfig("AAPL", "2025-08-01", **study_options())
                    )
                    instance._init_model()
                    kwargs = model.call_args.kwargs
                    self.assertEqual(kwargs["client_args"]["base_url"], expected_base)
                    self.assertEqual(kwargs["client_args"]["api_key"], expected_key)
                    self.assertEqual(kwargs["client_args"]["max_retries"], 6)
                    self.assertEqual(kwargs["client_args"]["timeout"], 180)
                    self.assertEqual(kwargs["model_id"], expected_model)
                    required = {"tool_choice": "required"}
                    extra = required if "evidence" in name else {}
                    self.assertEqual(kwargs["params"], expected_params | extra)

    def test_blank_environment_values_use_ollama_defaults(self):
        settings = {
            group + "_" + suffix: ""
            for group in GROUPS
            for suffix in ("BASE_URL", "API_KEY", "MODEL_ID", "SERVICE_TIER")
        }
        self.check_configuration(
            settings,
            "http://localhost:11434/v1",
            "ollama",
            "qwen3:8b",
            {"seed": 0, "temperature": 0.0},
        )

    def test_explicit_environment_values_are_preserved(self):
        values = {
            "BASE_URL": "http://example.invalid/v1",
            "API_KEY": "configured",  # pragma: allowlist secret - dummy test value
            "MODEL_ID": "custom-model",
            "SERVICE_TIER": "flex",
        }
        settings = {
            group + "_" + suffix: value
            for group in GROUPS
            for suffix, value in values.items()
        }
        self.check_configuration(
            settings,
            values["BASE_URL"],
            values["API_KEY"],
            values["MODEL_ID"],
            {"seed": 0, "temperature": 0.0, "service_tier": "flex"},
        )


if __name__ == "__main__":
    unittest.main()
