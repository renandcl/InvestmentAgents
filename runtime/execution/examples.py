"""All standalone agent and memory examples allocate a fresh managed run."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from runtime.core.context import (
    REPO_ROOT,
    Configuration,
    MemoryMode,
    MemoryStyle,
    RunConfig,
)
from runtime.core.logging import configure_logging
from runtime.core.telemetry import configure_tracing
from runtime.execution.lifecycle import create_run

if TYPE_CHECKING:
    from runtime.core.types import AgentFactory, RunResult


def run_example(
    agent_factory: AgentFactory,
    required_report_key: str,
    configuration: Configuration = Configuration.A1,
) -> RunResult:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ticker", default="AAPL")
    parser.add_argument("--date", default="2025-08-01")
    parser.add_argument(
        "--memory-mode", choices=list(MemoryMode), default=MemoryMode.PERSISTENT
    )
    parser.add_argument(
        "--memory-style", choices=list(MemoryStyle), default=MemoryStyle.EXTRACT
    )
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--dataset-hash", required=True)
    parser.add_argument(
        "--dataset-root", type=Path, default=REPO_ROOT / "data" / "datasets"
    )
    parser.add_argument("--memory-request-timeout", type=float, default=600.0)
    parser.add_argument("--message", default="Provide the analysis.")
    args = parser.parse_args()
    configure_logging()
    configure_tracing()
    options = {"output_root": args.output_root} if args.output_root else {}
    runtime = create_run(
        RunConfig(
            args.ticker,
            args.date,
            memory_mode=args.memory_mode,
            memory_style=args.memory_style,
            memory_request_timeout=args.memory_request_timeout,
            dataset_id=args.dataset_id,
            dataset_hash=args.dataset_hash,
            dataset_root=args.dataset_root,
            configuration=configuration,
            **options,
        )
    )
    result = asyncio.run(
        runtime.execute(agent_factory, args.message, required_report_key)
    )
    print(f"Run {result.run_id}: {result.status}; report: {result.report_path}")
    return result
