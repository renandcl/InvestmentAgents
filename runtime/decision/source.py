"""Committed evidence and risk of a finished A2 batch (spec 009 DL-013, DL-014)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from runtime.core.context import Configuration
from runtime.decision.contracts import Evidence, RiskMetrics


@dataclass(frozen=True)
class CommittedRun:
    run_id: str
    ticker: str
    date: str
    evidence: Evidence
    risk: RiskMetrics


def committed_runs(root: Path, dataset_hash: str) -> list[CommittedRun]:
    """Every succeeded A2 run of this dataset, by ticker folder."""
    runs = []
    for path in sorted(root.glob("*/*/run.sqlite3")):
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
            identity, config, status = db.execute(
                "SELECT identity,config,status FROM run"
            ).fetchone()
            state = dict(db.execute("SELECT key,value FROM state"))
        settings = json.loads(config)
        if (
            status == "SUCCEEDED"
            and settings.get("configuration") == Configuration.A2
            and settings["dataset_hash"] == dataset_hash
        ):
            run = json.loads(identity)
            runs.append(
                CommittedRun(
                    run["run_id"],
                    run["ticker"].upper(),
                    run["current_date"],
                    Evidence.model_validate_json(state["evidence"]),
                    RiskMetrics.model_validate_json(state["risk"]),
                )
            )
    return runs
