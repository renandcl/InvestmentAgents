"""Point-in-time decision outcomes from a dataset's scoring file (spec 010 RM-004)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from runtime.providers.dataset import DatasetMismatch, load_manifest
from runtime.store.artifacts import hash_file


@dataclass(frozen=True)
class Outcome:
    ticker: str
    date: str
    exit_date: str
    ticker_return: float
    benchmark_return: float

    @property
    def excess_return(self) -> float:
        return self.ticker_return - self.benchmark_return


def load_outcome(
    dataset_dir: Path, dataset_hash: str, ticker: str, date: str, before: str
) -> Outcome:
    """Return the outcome of (ticker, date) only if its exit close precedes `before`."""
    manifest = load_manifest(dataset_dir, dataset_hash)
    path = dataset_dir.parent.parent / "scoring" / dataset_dir.name / "scoring.json"
    if hash_file(path) != manifest["scoring"]["scoring.json"]:
        raise DatasetMismatch("Scoring file hash does not match")
    rows = [
        row
        for row in json.loads(path.read_text(encoding="utf-8"))
        if row["date"] == date
    ]
    if not rows or rows[0]["exit_date"] >= before:
        raise DatasetMismatch("The outcome is not public before the target date")
    returns = {
        row["ticker"]: row["exit_close"] / row["execution_close"] - 1 for row in rows
    }
    return Outcome(
        ticker,
        date,
        rows[0]["exit_date"],
        returns[ticker],
        sum(returns.values()) / len(returns),
    )
