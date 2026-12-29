"""Run one architecture over a frozen study dataset, one ticker chain at a time."""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Any, Unpack

from agents.hooks.contracts import ContractError
from agents.investment_manager.agent import InvestmentManager
from agents.single_agent.agent import SingleAgent
from agents.structured_harness.harness import StructuredHarness
from agents.structured_harness.replay import ReplayHarness
from runtime.core.context import (
    REPO_ROOT,
    SOURCE_POLICY,
    Configuration,
    MemoryMode,
    MemoryStyle,
    RunConfig,
    contained,
    identifier,
)
from runtime.core.errors import RunExecutionError, StateStoreUnavailable
from runtime.core.logging import configure_logging
from runtime.core.telemetry import configure_tracing, step
from runtime.decision.contracts import PolicyLimits
from runtime.execution.lifecycle import create_run
from runtime.providers.dataset import load_manifest

if TYPE_CHECKING:
    from runtime.core.context import RunConfigOptions
    from runtime.core.types import AgentFactory, RunResult

ATTEMPTS = 3
TICKER_MARKER = "ticker_key.json"
ROOT_AGENTS: dict[Configuration, AgentFactory] = {
    Configuration.A0: SingleAgent,
    Configuration.A1: InvestmentManager,
    Configuration.A2: StructuredHarness,
    Configuration.A3: ReplayHarness,
    Configuration.A3T: ReplayHarness,
}


async def run_analysis(
    ticker: str, date: str, **config_options: Unpack[RunConfigOptions]
) -> RunResult:
    """Return a committed RunResult, or raise an error carrying the run identity."""
    runtime = create_run(RunConfig(ticker, date, **config_options))
    configuration = runtime.config.configuration
    run_id = runtime.context.run_id
    identity = {"run_id": run_id, "ticker": ticker, "date": date}
    with step(run_id, f"{configuration} {ticker} {date}", identity) as outputs:
        result = await runtime.execute(
            ROOT_AGENTS[configuration],
            "Execute the investment analyses.",
            (
                "evidence_orchestrator_report"
                if configuration.typed
                else "investment_manager_report"
            ),
        )
        outputs |= json.loads(runtime.store.read_snapshot().values["outcome"])
    return result


def recorded_runs(folder: Path) -> list[dict[str, Any]]:
    """Read the date, status and dataset of every initialized run in a folder."""
    runs = []
    for database in sorted(folder.glob("*/run.sqlite3")):
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            try:
                row = db.execute(
                    "SELECT identity,config,status FROM run WHERE singleton=1"
                ).fetchone()
            except sqlite3.OperationalError:
                row = None
        if row is None:
            continue  # Interrupted initialization: an uncommitted attempt.
        identity, config, status = row
        runs.append(
            {
                "date": json.loads(identity)["current_date"],
                "status": status,
                "dataset": (
                    json.loads(config).get("dataset_id"),
                    json.loads(config).get("dataset_hash"),
                    json.loads(config).get("source_policy"),
                    json.loads(config).get("memory_mode"),
                    json.loads(config).get("memory_style", MemoryStyle.EXTRACT.value),
                    json.loads(config).get("configuration", Configuration.A1.value),
                    json.loads(config).get("seed"),
                    json.loads(config).get("temperature"),
                    json.loads(config).get("policy_limits"),
                    json.loads(config).get("source_root"),
                    json.loads(config).get("decision_model"),
                ),
            }
        )
    return runs


def run_chain(
    ticker: str,
    dates: Sequence[str],
    folder: Path,
    options: RunConfigOptions,
) -> bool:
    """Run dates in order after the succeeded prefix; stop at a failing date."""
    succeeded = {
        run["date"] for run in recorded_runs(folder) if run["status"] == "SUCCEEDED"
    }
    pending = list(dates)
    while pending and pending[0] in succeeded:
        pending.pop(0)
    for date in pending:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                result = asyncio.run(
                    run_analysis(ticker, date, output_root=folder, **options)
                )
                print(f"Run {result.run_id}: {result.status}; {ticker} {date}")
                break
            except RunExecutionError as error:
                print(f"{error}; {ticker} {date} attempt {attempt}")
            except (ContractError, StateStoreUnavailable, OSError) as error:
                print(
                    f"Initialization failed for {ticker} on {date} "
                    f"attempt {attempt}: {type(error).__name__}"
                )
        else:
            print(f"{ticker} incomplete: {date} failed {ATTEMPTS} times")
            return False
    return True


def claim_root(output_root: Path, dataset: tuple[Any, ...]) -> bool:
    """Atomically bind an output root to one batch's settings; True if they match."""
    with closing(sqlite3.connect(output_root / "batch.sqlite3", timeout=30)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS batch"
            " (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), settings TEXT)"
        )
        db.execute("INSERT OR IGNORE INTO batch VALUES (1, ?)", [json.dumps(dataset)])
        (settings,) = db.execute("SELECT settings FROM batch").fetchone()
    return tuple(json.loads(settings)) == dataset


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--dataset-hash", required=True)
    parser.add_argument(
        "--dataset-root", type=Path, default=REPO_ROOT / "data" / "datasets"
    )
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument(
        "--memory-mode",
        choices=[mode.value for mode in MemoryMode],
        default=MemoryMode.PERSISTENT.value,
    )
    parser.add_argument(
        "--memory-style",
        choices=[style.value for style in MemoryStyle],
        default=MemoryStyle.EXTRACT.value,
    )
    parser.add_argument(
        "--configuration",
        choices=[configuration.value for configuration in ROOT_AGENTS],
        default=Configuration.A1.value,
        help="A0 runs one agent with the analysts' tools; A1 the agent hierarchy;"
        " A2 the analysts, then a typed decision and a policy; A3 a decision model"
        " over an A2 batch's evidence; A3T an agent with that model as a tool.",
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument(
        "--max-volatility", type=float, help="A2, A3 and A3T: annualized, over 20 days."
    )
    parser.add_argument("--max-misses", type=int, help="A2, A3 and A3T.")
    parser.add_argument(
        "--source-root", type=Path, help="A3 and A3T: the finished A2 output root."
    )
    parser.add_argument(
        "--decision-model",
        help="A3 and A3T: the Jev model ID, such as jev-1.14.0.",
    )
    parser.add_argument(
        "--ticker",
        action="append",
        help="Run only this manifest ticker's chain; repeat for several.",
    )
    args = parser.parse_args(argv)
    if (
        args.memory_style == MemoryStyle.REFLECT
        and args.memory_mode != MemoryMode.PERSISTENT
    ):
        parser.error("--memory-style REFLECT requires --memory-mode PERSISTENT")
    given = (args.max_volatility is not None, args.max_misses is not None)
    configuration = Configuration(args.configuration)
    if given != (configuration.typed,) * 2:
        parser.error("Only A2, A3 and A3T require --max-volatility and --max-misses")
    replay = (args.source_root is not None, args.decision_model is not None)
    if replay != (configuration.replays,) * 2:
        parser.error("Only A3 and A3T require --source-root and --decision-model")
    limits = None
    if configuration.typed:
        limits = PolicyLimits(
            max_volatility=args.max_volatility, max_misses=args.max_misses
        )
    configure_logging()
    configure_tracing()
    dataset_root = args.dataset_root.absolute()
    output_root = args.output_root.absolute()
    source_root = args.source_root and args.source_root.absolute()
    try:
        directory = contained(dataset_root, identifier(args.dataset_id))
        manifest = load_manifest(directory, args.dataset_hash)
    except (ContractError, OSError) as error:
        print(f"Dataset refused: {error}")
        return 1
    tickers = {
        ticker: key
        for ticker, key in manifest["tickers"].items()
        if not args.ticker or ticker in args.ticker
    }
    if len(tickers) != len(set(args.ticker or tickers)):
        print(f"Tickers refused: the manifest has {', '.join(manifest['tickers'])}")
        return 1
    dataset = (
        args.dataset_id,
        args.dataset_hash,
        SOURCE_POLICY,
        args.memory_mode,
        args.memory_style,
        args.configuration,
        args.seed,
        args.temperature,
        limits and limits.model_dump(),
        source_root and str(source_root),
        args.decision_model,
    )
    folders = (
        [output_root, *(p for p in output_root.iterdir() if p.is_dir())]
        if output_root.is_dir()
        else []
    )
    if any(run["dataset"] != dataset for f in folders for run in recorded_runs(f)):
        print(
            f"Output root {output_root} holds runs of another dataset, source policy,"
            " memory mode, memory style, configuration, seed, temperature,"
            " policy limits, source root or decision model"
        )
        return 1
    output_root.mkdir(parents=True, exist_ok=True)
    if not claim_root(output_root, dataset):
        print(f"Output root {output_root} is claimed by other batch settings")
        return 1
    options: RunConfigOptions = {
        "dataset_id": args.dataset_id,
        "dataset_hash": args.dataset_hash,
        "dataset_root": dataset_root,
        "memory_mode": MemoryMode(args.memory_mode),
        "memory_style": MemoryStyle(args.memory_style),
        "configuration": Configuration(args.configuration),
        "seed": args.seed,
        "temperature": args.temperature,
        "policy_limits": limits,
        "source_root": source_root,
        "decision_model": args.decision_model,
    }
    dates = [item["date"] for item in manifest["dates"]]
    incomplete = []
    for ticker, key in tickers.items():
        folder = output_root / key
        folder.mkdir(parents=True, exist_ok=True)
        (folder / TICKER_MARKER).write_text(
            json.dumps({"ticker": ticker, "key": key}), encoding="utf-8"
        )
        if not run_chain(ticker, dates, folder, options):
            incomplete.append(ticker)
    print(f"Batch complete: {len(tickers) - len(incomplete)} chains complete")
    if incomplete:
        print(f"Incomplete: {', '.join(incomplete)}")
    return 1 if incomplete else 0


if __name__ == "__main__":
    raise SystemExit(main())
