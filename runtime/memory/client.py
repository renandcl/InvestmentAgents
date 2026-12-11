"""Owned Mem0 workers with private stores and optional validated historical seeds."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agents.hooks.contracts import MAX_MEMORY_MATCHES, ContractError
from runtime.core.context import (
    MEMORY_EMBEDDING_MODEL,
    REPO_ROOT,
    MemoryMode,
    memory_llm_model,
)
from runtime.core.errors import RunContextMismatch
from runtime.memory.snapshots import prepare_seeds

if TYPE_CHECKING:
    from runtime.core.types import MemoryService
    from runtime.execution.lifecycle import RunRuntime


class NullMemory:
    def search_memories(
        self, current_situation: str, ticker: str, n_matches: int = 2
    ) -> dict[str, Any]:
        return {"results": []}

    def get_memories(self) -> dict[str, Any]:
        return {"results": []}

    def add_memory(self, memory: str, ticker: str) -> Any:
        return None

    def add_lesson(self, memory: str, ticker: str, analysis_date: str) -> Any:
        return None


MEMORY_LLM_MAX_TOKENS = 8000


def memory_config(root: Path) -> dict[str, Any]:
    return {
        "history_db_path": str(root / "history.sqlite3"),
        "vector_store": {
            "provider": "chroma",
            "config": {
                "collection_name": "agent_memories",
                "path": str(root / "chroma"),
            },
        },
        "llm": {
            "provider": "openai",
            "config": {
                "model": memory_llm_model(),
                "max_tokens": MEMORY_LLM_MAX_TOKENS,
                "openai_base_url": "http://localhost:11434/v1",
                "api_key": "ollama",  # pragma: allowlist secret
            },
        },  # pragma: allowlist secret
        "embedder": {
            "provider": "openai",
            "config": {
                "model": MEMORY_EMBEDDING_MODEL,
                "openai_base_url": "http://localhost:11434/v1",
                "api_key": "ollama",  # pragma: allowlist secret
                "embedding_dims": 1024,
            },
        },  # pragma: allowlist secret
    }


class RunMemory:
    def __init__(self, runtime: RunRuntime, agent_id: str) -> None:
        self.runtime = runtime
        self.agent_id = agent_id
        self.process: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._responses: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._closed = False
        self.root = runtime.context.path("memory", agent_id)
        # Register before Popen/import/initialization, including partial startup.
        runtime.resources.register(self.close, abort=self.abort)
        self._start()

    def _start(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.runtime.context.path("memory", self.agent_id)
        if self.runtime.config.memory_mode == MemoryMode.PERSISTENT:
            prepare_seeds(self.runtime, self.agent_id)
        environment = dict(os.environ)
        environment.update(
            {
                "INVESTMENT_RUN_ID": self.runtime.context.run_id,
                "MEM0_DIR": str(self.root / "vendor"),
                "MEM0_TELEMETRY": "false",
                "ANONYMIZED_TELEMETRY": "false",
                "PYTHONUTF8": "1",
            }
        )
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "runtime.memory.worker",
                "--run-root",
                str(self.runtime.context.run_root),
                "--agent-id",
                self.agent_id,
            ],
            cwd=REPO_ROOT,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        process = self.process

        def read() -> None:
            try:
                for line in process.stdout:
                    self._responses.put(line)
            finally:
                self._responses.put(None)

        self._reader = threading.Thread(
            target=read, daemon=True, name="run-memory-response"
        )
        self._reader.start()
        self._request(
            {
                "method": "initialize",
                "persistent": self.runtime.config.memory_mode == MemoryMode.PERSISTENT,
                "analysis_date": self.runtime.context.current_date,
            }
        )

    def _request(self, request: dict[str, Any]) -> Any:
        self.runtime.assert_running()
        with self._lock:
            if self._closed or self.process is None or self.process.poll() is not None:
                raise ContractError("Run memory worker is unavailable")
            try:
                self.process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
                self.process.stdin.flush()
                line = self._responses.get(
                    timeout=self.runtime.config.memory_request_timeout
                )
                if line is None:
                    raise ValueError
                response = json.loads(line)
                if response.get("ok") is not True:
                    raise ValueError
                return response.get("result")
            except (OSError, ValueError, queue.Empty):
                self.abort()
                raise ContractError("Run memory operation failed") from None

    def _ticker(self, ticker: str) -> None:
        if ticker != self.runtime.context.ticker:
            raise RunContextMismatch("Memory ticker does not match its run")

    def add_memory(self, memory: str, ticker: str) -> Any:
        self._ticker(ticker)
        return self._request({"method": "add", "memory": memory})

    def add_lesson(self, memory: str, ticker: str, analysis_date: str) -> Any:
        """Store a graded lesson verbatim under the date it is about (spec 010)."""
        self._ticker(ticker)
        return self._request(
            {"method": "lesson", "memory": memory, "analysis_date": analysis_date}
        )

    def search_memories(
        self, current_situation: str, ticker: str, n_matches: int = 2
    ) -> dict[str, Any]:
        self._ticker(ticker)
        if type(n_matches) is not int or not 1 <= n_matches <= MAX_MEMORY_MATCHES:
            raise ContractError("Invalid memory result limit")
        return self._request(
            {"method": "search", "query": current_situation, "top_k": n_matches}
        )

    def get_memories(self) -> dict[str, Any]:
        return self._request({"method": "get_all"})

    def abort(self) -> None:
        process = self.process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        process = self.process
        if process is None:
            return
        try:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.abort()
        finally:
            if self._reader is not None:
                self._reader.join(timeout=2)
            if process.stdout:
                process.stdout.close()


def create_memory(runtime: RunRuntime, agent_id: str) -> MemoryService:
    if runtime.config.memory_mode == MemoryMode.OFF:
        return NullMemory()
    return RunMemory(runtime, agent_id)
