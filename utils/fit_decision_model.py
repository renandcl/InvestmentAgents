"""Fit A3's logistic model on a finished A2 batch (spec 009 DL-014).

uv run python -m utils.fit_decision_model --source-root data/runs/a2 --dataset-id study-2 \
    --dataset-hash SHA256 --through 2026-06-05 --cutoff 2026-06-19 --epsilon 0.01 \
    --cost 0.002 --penalty 0.01 --output data/models/a3.json
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from runtime.core.context import REPO_ROOT
from runtime.decision.labels import LabelRule
from runtime.decision.logistic import LogisticModel, features, fit
from runtime.decision.source import committed_runs
from runtime.providers.outcomes import load_outcome


def fit_batch(
    root: Path,
    dataset_dir: Path,
    dataset_hash: str,
    *,
    through: str,
    cutoff: str,
    labels: LabelRule,
    penalty: float,
) -> LogisticModel:
    """Fit the runs dated up to `through`; refuse an exit on or after `cutoff`."""
    rows, actions = [], []
    for run in committed_runs(root, dataset_hash):
        if run.date <= through:
            outcome = load_outcome(
                dataset_dir, dataset_hash, run.ticker, run.date, cutoff
            )
            rows.append(features(run.evidence.signals, run.risk))
            actions.append(labels.action(outcome))
    return fit(rows, actions, cutoff=cutoff, penalty=penalty, labels=labels)


def iso_date(value: str) -> str:
    """Dates are compared as text, so 20260619 becomes 2026-06-19."""
    return date.fromisoformat(value).isoformat()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--dataset-hash", required=True)
    parser.add_argument(
        "--through", type=iso_date, required=True, help="Last decision date to fit."
    )
    parser.add_argument(
        "--cutoff", type=iso_date, required=True, help="Every exit precedes it."
    )
    parser.add_argument("--epsilon", type=float, required=True)
    parser.add_argument("--cost", type=float, required=True)
    parser.add_argument("--excess", action="store_true", help="Label excess returns.")
    parser.add_argument("--penalty", type=float, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    model = fit_batch(
        args.source_root.absolute(),
        REPO_ROOT / "data" / "datasets" / args.dataset_id,
        args.dataset_hash,
        through=args.through,
        cutoff=args.cutoff,
        labels=LabelRule(epsilon=args.epsilon, cost=args.cost, excess=args.excess),
        penalty=args.penalty,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(model.model_dump_json(indent=2))
    print(f"{args.output}: {model.rows} rows, sha256 {model.sha256}")


if __name__ == "__main__":
    main()
