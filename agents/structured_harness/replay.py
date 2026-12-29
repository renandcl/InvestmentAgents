"""Configurations A3 and A3T: a decision model over A2's committed evidence (spec 009 DL-013, DL-022)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

from strands.agent import AgentResult
from strands.decisions import TypeSafeDecisionModel

from agents.hooks.contracts import ContractError
from agents.structured_harness.harness import commit_decision
from runtime.core.context import Configuration
from runtime.decision.contracts import Evidence, RiskMetrics
from runtime.decision.decision_model import ask
from runtime.decision.tool_agent import decide_with_tool

if TYPE_CHECKING:
    from runtime.core.context import RunConfig
    from runtime.execution.lifecycle import RunRuntime


def committed_run(config: RunConfig) -> tuple[str, dict[str, str]]:
    """The run ID and state of the succeeded A2 run with this date, dataset and limits."""
    expected = (
        config.current_date,
        "SUCCEEDED",
        "A2",
        config.dataset_hash,
        config.policy_limits.model_dump(),
    )
    folder = config.source_root / config.output_root.name
    for path in sorted(folder.glob("*/run.sqlite3")):
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
            if path.stat().st_size == 0:
                continue  # Interrupted initialization: an uncommitted attempt.
            row = db.execute("SELECT identity,config,status FROM run").fetchone()
            state = dict(db.execute("SELECT key,value FROM state"))
        if row is None:
            continue
        identity, source = json.loads(row[0]), json.loads(row[1])
        found = (
            identity["current_date"],
            row[2],
            source["configuration"],
            source["dataset_hash"],
            source["policy_limits"],
        )
        if found == expected:
            return identity["run_id"], state
    raise ContractError("The source root has no matching succeeded A2 run")


class ReplayHarness:
    def __init__(self, *, runtime: RunRuntime) -> None:
        self.runtime = runtime

    async def invoke_async(self, message: str) -> AgentResult:
        runtime, config = self.runtime, self.runtime.config
        run_id, state = committed_run(config)
        evidence = Evidence.model_validate_json(state["evidence"])
        risk = RiskMetrics.model_validate_json(state["risk"])
        runtime.store.commit_results(
            {
                "source": {"run_id": run_id},
                "evidence_orchestrator_report": evidence.model_dump(),
            }
        )
        model = TypeSafeDecisionModel(model_id=config.decision_model)
        if config.configuration == Configuration.A3T:
            decision = await decide_with_tool(runtime, model, evidence, risk)
        else:
            decision = await ask(runtime, model, evidence, risk)
        return commit_decision(runtime, evidence, risk, decision)
