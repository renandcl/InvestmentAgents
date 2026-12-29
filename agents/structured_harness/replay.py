"""Configuration A3: a decision model over A2's committed evidence (spec 009 DL-013)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

from strands.agent import AgentResult

from agents.hooks.contracts import ContractError
from agents.structured_harness.harness import commit_decision
from runtime.decision.contracts import Evidence, RiskMetrics
from runtime.decision.decision_model import ask, decision_model

if TYPE_CHECKING:
    from pathlib import Path

    from runtime.execution.lifecycle import RunRuntime


def committed_run(folder: Path, date: str) -> tuple[str, dict[str, str]]:
    """The run ID and state of the folder's succeeded A2 run on this date."""
    for path in sorted(folder.glob("*/run.sqlite3")):
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
            if path.stat().st_size == 0:
                continue  # Interrupted initialization: an uncommitted attempt.
            row = db.execute("SELECT identity,config,status FROM run").fetchone()
            state = dict(db.execute("SELECT key,value FROM state"))
        if row is None:
            continue
        identity, config = json.loads(row[0]), json.loads(row[1])
        if (identity["current_date"], config["configuration"], row[2]) == (
            date,
            "A2",
            "SUCCEEDED",
        ):
            return identity["run_id"], state
    raise ContractError("The source root has no succeeded A2 run for this date")


class ReplayHarness:
    def __init__(self, *, runtime: RunRuntime) -> None:
        self.runtime = runtime

    async def invoke_async(self, message: str) -> AgentResult:
        runtime, config = self.runtime, self.runtime.config
        run_id, state = committed_run(
            config.source_root / config.output_root.name, config.current_date
        )
        evidence = Evidence.model_validate_json(state["evidence"])
        risk = RiskMetrics.model_validate_json(state["risk"])
        runtime.store.commit_results(
            {
                "source": {"run_id": run_id},
                "evidence_orchestrator_report": evidence.model_dump(),
            }
        )
        model = decision_model(config.decision_model)
        decision = await ask(runtime, model, evidence, risk)
        return commit_decision(runtime, evidence, risk, decision)
