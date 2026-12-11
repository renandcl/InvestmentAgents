"""Memory adapters and worker scoping are explicit; parent imports stay inert."""

import importlib.util
import io
import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from isolation_helpers import new_runtime

from agents.hooks.services import memory_query
from agents.hooks.specs import AGENT_SPECS
from runtime.memory.client import embedding_input, memory_config
from runtime.memory.snapshots import SEARCH_CANDIDATES
from runtime.memory.worker import serve

ROOT = Path(__file__).resolve().parents[1]


class MemoryConfigurationTests(unittest.TestCase):
    def test_memory_model_id_replaces_only_the_llm(self):
        with patch.dict(os.environ, {"MEMORY_MODEL_ID": "gpt-oss:120b-cloud"}):
            config = memory_config(Path("memory"))
        self.assertEqual(config["llm"]["config"]["model"], "gpt-oss:120b-cloud")
        self.assertEqual(config["llm"]["config"]["max_tokens"], 8000)
        self.assertEqual(config["embedder"]["config"]["model"], "qwen3-embedding:0.6b")
        overrides = {
            "MEMORY_BASE_URL": "https://llm.example/v1",
            "MEMORY_EMBEDDING_BASE_URL": "https://embed.example/v1",
            "MEMORY_EMBEDDING_MODEL_ID": "text-embedding-3-small",
            "MEMORY_EMBEDDING_DIMS": "1536",
        }
        with patch.dict(os.environ, overrides):
            config = memory_config(Path("memory"))
        self.assertEqual(
            config["llm"]["config"]["openai_base_url"], "https://llm.example/v1"
        )
        bedrock = {
            "MEMORY_EMBEDDING_PROVIDER": "aws_bedrock",
            "MEMORY_EMBEDDING_MODEL_ID": "amazon.titan-embed-text-v2:0",
            "MEMORY_EMBEDDING_REGION": "us-east-2",
        }
        with patch.dict(os.environ, bedrock):
            titan = memory_config(Path("memory"))["embedder"]
            self.assertEqual(len(embedding_input("x" * 60_000)), 16_000)
            policy = AGENT_SPECS["trader"].memory
            snapshot = {key: "x" * 9_000 for _, key in policy.query_fields}
            snapshot["research_manager_report"] = "CUT EXPOSURE"
            query = memory_query(policy, snapshot)
            self.assertLessEqual(len(query), 16_000)
            self.assertIn("Investment Plan: CUT EXPOSURE", query)
        self.assertEqual(len(embedding_input("x" * 60_000)), 60_000)
        self.assertEqual(
            titan,
            {
                "provider": "aws_bedrock",
                "config": {
                    "model": "amazon.titan-embed-text-v2:0",
                    "embedding_dims": None,
                    "aws_region": "us-east-2",
                },
            },
        )
        del overrides["MEMORY_EMBEDDING_DIMS"]
        with patch.dict(os.environ, overrides):
            native = memory_config(Path("memory"))
        self.assertIsNone(native["embedder"]["config"]["embedding_dims"])
        self.assertEqual(
            config["embedder"]["config"],
            {
                "model": "text-embedding-3-small",
                "openai_base_url": "https://embed.example/v1",
                "api_key": "ollama",  # pragma: allowlist secret
                "embedding_dims": 1536,
            },
        )

    def test_memory_queries_use_entity_filters_and_top_k(self):
        with TemporaryDirectory() as tmp:
            runtime = new_runtime(Path(tmp))
            backend = Mock()
            backend.add.return_value = {}
            backend.search.return_value = {"results": []}
            backend.get_all.return_value = {"results": []}
            factory = Mock(return_value=backend)
            requests = [
                {"method": "initialize", "analysis_date": "2026-01-01"},
                {"method": "add", "memory": "example"},
                {"method": "get_all"},
                {"method": "search", "query": "query", "top_k": 3},
            ]
            source = io.StringIO("\n".join(json.dumps(request) for request in requests))
            output = io.StringIO()
            with (
                patch.dict(
                    sys.modules,
                    {
                        "mem0": SimpleNamespace(
                            Memory=SimpleNamespace(from_config=factory)
                        )
                    },
                ),
                patch.dict(
                    os.environ,
                    {
                        "INVESTMENT_RUN_ID": runtime.context.run_id,
                        "MEM0_DIR": str(
                            runtime.context.path("memory", "trader", "vendor")
                        ),
                        "MEM0_TELEMETRY": "false",
                    },
                ),
                patch("sys.stdin", source),
                patch("sys.stdout", output),
            ):
                serve(runtime.context.run_root, "trader")
            self.assertTrue(
                all(json.loads(line)["ok"] for line in output.getvalue().splitlines())
            )
            filters = {"user_id": runtime.context.run_id, "agent_id": "trader"}
            backend.get_all.assert_called_once_with(filters=filters)
            backend.search.assert_called_once_with(
                "query", filters=filters, top_k=SEARCH_CANDIDATES
            )
            backend.add.assert_called_once_with(
                "example",
                **filters,
                metadata={"analysis_date": "2026-01-01"},
                infer=True,
            )
            config = factory.call_args.args[0]
            self.assertEqual(
                config["history_db_path"],
                str(runtime.context.path("memory", "trader", "history.sqlite3")),
            )

    def test_all_five_adapters_require_runtime_and_use_its_memory(self):
        paths = list(ROOT.glob("agents/**/memory.py"))
        self.assertEqual(len(paths), 5)
        with TemporaryDirectory() as tmp:
            runtime = new_runtime(Path(tmp))
            for path in paths:
                spec = importlib.util.spec_from_file_location(
                    "memory_service_test", path
                )
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                with self.assertRaises(TypeError):
                    module.MemoryService()
                with patch.object(
                    runtime, "memory_for", return_value=Mock()
                ) as factory:
                    service = module.MemoryService(runtime=runtime)
                    self.assertIs(service, factory.return_value)
                    factory.assert_called_once()
