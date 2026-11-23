"""Explicit provider environment and owned MCP acquisition."""

from __future__ import annotations

import os
import shutil
from typing import TYPE_CHECKING

from dotenv import dotenv_values
from mcp import StdioServerParameters, stdio_client
from strands.tools.mcp import MCPClient

from runtime.core.context import REPO_ROOT
from runtime.core.errors import RunContextMismatch

if TYPE_CHECKING:
    from runtime.execution.lifecycle import RunRuntime

PROVIDERS = frozenset(
    {
        "yfin-market-data-server",
        "stockstats-market-data-server",
        "edgar-fundamentals-data-server",
        "finnhub-fundamentals-data-server",
        "finnhub-news-data-server",
        "reddit-news-data-server",
        "gdelt-news-data-server",
    }
)
VENDOR_KEYS = ("FINNHUB_API_KEY", "SEC_USER_AGENT")


def server_parameters(
    runtime: RunRuntime, provider: str, *, env_file: bool = False
) -> StdioServerParameters:
    runtime.assert_running()
    if provider not in PROVIDERS:
        raise RunContextMismatch("Unregistered MCP provider")
    root = runtime.context.path("cache", provider)
    expected = {
        "INVESTMENT_RUN_ID": runtime.context.run_id,
        "INVESTMENT_CACHE_ROOT": str(root),
        **runtime.dataset.environment(),
    }
    server = REPO_ROOT / "mcp-servers" / provider
    args = ["run"]
    if env_file:
        path = server / ".env"
        values = dotenv_values(path, interpolate=False) if path.exists() else {}
        if any(key in values for key in expected):
            raise RunContextMismatch(
                "Provider env file conflicts with host run context"
            )
        args.extend(["--env-file", str(path)])
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in VENDOR_KEYS and not key.startswith("REDDIT_")
    }
    environment.update(expected)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["PYTHONPATH"] = str(REPO_ROOT) + (
        os.pathsep + environment["PYTHONPATH"] if environment.get("PYTHONPATH") else ""
    )
    for name in ("XDG_CACHE_HOME", "LOCALAPPDATA", "APPDATA"):
        environment[name] = str(runtime.context.path("cache", provider, "vendor"))
    for name in ("TMP", "TEMP", "TMPDIR"):
        environment[name] = str(runtime.context.path("cache", provider, "temporary"))
    args.append(str(server / "main.py"))
    root.mkdir(parents=True, exist_ok=True)
    runtime.context.path("cache", provider, "vendor").mkdir(exist_ok=True)
    runtime.context.path("cache", provider, "temporary").mkdir(exist_ok=True)
    uv = shutil.which("uv") or "uv"
    return StdioServerParameters(
        command=uv, args=args, env=environment, cwd=str(REPO_ROOT)
    )


def start_mcp(
    runtime: RunRuntime, provider: str, *, env_file: bool = False
) -> MCPClient:
    parameters = server_parameters(runtime, provider, env_file=env_file)
    client = MCPClient(lambda: stdio_client(parameters))
    runtime.resources.register(lambda: client.stop(None, None, None))
    client.start()
    return client
