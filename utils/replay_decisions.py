"""Decide again over a finished A2 batch with the fitted model (A3, spec 009 DL-013).

uv run python -m utils.replay_decisions --source-root data/runs/a2 --dataset-id study-2 \
    --dataset-hash SHA256 --model data/models/a3.json --max-volatility V --max-misses N \
    --output-root data/runs/a3
"""

from __future__ import annotations

import argparse
import asyncio
from functools import partial
from pathlib import Path

from agents.structured_harness.replay import ReplayHarness
from runtime.core.context import REPO_ROOT, Configuration, MemoryMode, RunConfig
from runtime.decision.contracts import DecisionSettings, PolicyLimits, ReplaySource
from runtime.decision.logistic import LogisticModel, LogisticProvider
from runtime.decision.source import committed_runs
from runtime.execution.lifecycle import create_run


def replay(
    source_root: Path,
    output_root: Path,
    model: LogisticModel,
    limits: PolicyLimits,
    *,
    dataset_root: Path,
    dataset_id: str,
    dataset_hash: str,
) -> int:
    """Replay the runs dated from the model's cutoff on; return how many."""
    runs = [
        run
        for run in committed_runs(source_root, dataset_hash)
        if run.date >= model.cutoff
    ]
    output_root.mkdir(parents=True)  # One batch per root: an existing one is refused.
    for run in runs:
        config = RunConfig(
            run.ticker,
            run.date,
            output_root=output_root / run.ticker,
            memory_mode=MemoryMode.OFF,
            configuration=Configuration.A3,
            decision=DecisionSettings(limits=limits),
            source=ReplaySource(
                run_id=run.run_id,
                evidence_sha256=run.sha256,
                model_sha256=model.sha256,
            ),
            dataset_root=dataset_root,
            dataset_id=dataset_id,
            dataset_hash=dataset_hash,
        )
        harness = partial(ReplayHarness, source=run, provider=LogisticProvider(model))
        asyncio.run(create_run(config).execute(harness, "Replay", "outcome"))
    return len(runs)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--dataset-hash", required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--max-volatility", type=float, required=True)
    parser.add_argument("--max-misses", type=int, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args()
    count = replay(
        args.source_root.absolute(),
        args.output_root.absolute(),
        LogisticModel.model_validate_json(args.model.read_text(encoding="utf-8")),
        PolicyLimits(max_volatility=args.max_volatility, max_misses=args.max_misses),
        dataset_root=REPO_ROOT / "data" / "datasets",
        dataset_id=args.dataset_id,
        dataset_hash=args.dataset_hash,
    )
    print(f"{args.output_root}: {count} decisions replayed")


if __name__ == "__main__":
    main()
