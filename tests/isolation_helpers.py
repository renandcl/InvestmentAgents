"""Test-only fixtures; production report ownership is exercised through RunStore."""

import atexit
import json
import shutil
import tempfile
from datetime import date, datetime, time, timedelta
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from agents.hooks.specs import AGENT_SPECS
from runtime.core.context import MemoryMode, RunConfig, allocate_context
from runtime.core.types import Contribution
from runtime.execution.agent import Invocation
from runtime.execution.lifecycle import RunRuntime
from runtime.providers.dataset import resolve_copy
from runtime.providers.timecut import NEW_YORK, format_instant
from runtime.store import RunStore
from runtime.store.artifacts import hash_file

DATASETS = Path(tempfile.mkdtemp(prefix="study-datasets-")).resolve()
atexit.register(shutil.rmtree, DATASETS, True)


def write_dataset(root, dataset_id, pairs, files=(("prices.json", {"records": []}),)):
    """Write a minimal frozen dataset and return its manifest hash."""
    folder = Path(root) / dataset_id
    copies, dates = {}, {}
    for ticker, day in pairs:
        key = uuid4().hex[:16]
        copy = folder / "copies" / key
        copy.mkdir(parents=True)
        for name, content in files:
            (copy / name).write_text(json.dumps(content), encoding="utf-8")
        copies[f"{ticker}|{day}"] = {
            "key": key,
            "files": {name: hash_file(copy / name) for name, _ in files},
        }
        midnight = datetime.combine(date.fromisoformat(day), time.min, NEW_YORK)
        dates[day] = {
            "date": day,
            "cutoff": format_instant(midnight - timedelta(days=1)),
        }
    tickers = {ticker: uuid4().hex[:16] for ticker, _ in pairs}
    manifest = {"version": 1, "dataset_id": dataset_id, "tickers": tickers}
    manifest["copies"] = copies
    manifest["dates"] = [dates[day] for day in sorted(dates)]
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return hash_file(folder / "manifest.json")


@cache
def study_options(ticker="AAPL", current_date="2025-08-01"):
    """Return RunConfig dataset options for a one-copy dataset of this pair."""
    dataset_id = uuid4().hex
    digest = write_dataset(DATASETS, dataset_id, [(ticker.upper(), current_date)])
    return {"dataset_id": dataset_id, "dataset_hash": digest, "dataset_root": DATASETS}


class State(dict):
    def set(self, key, value):
        self[key] = value


def new_runtime(root, ticker="AAPL", current_date="2025-08-01"):
    config = RunConfig(
        ticker,
        current_date,
        output_root=root,
        memory_mode=MemoryMode.OFF,
        **study_options(ticker, current_date),
    )
    dataset = resolve_copy(config)
    context = allocate_context(config)
    store = RunStore(context)
    store.initialize(
        config,
        {
            "code_revision": None,
            "dirty": None,
            "lockfile_hash": None,
            "prompt_hashes": {},
        },
        dataset,
    )
    store.transition("CREATED", "RUNNING")
    return RunRuntime(config, context, store, dataset)


def fixture_replace(runtime, values):
    """Load analyst inputs directly for unit tests, never an application fallback."""
    assert values.get("ticker", runtime.context.ticker) == runtime.context.ticker
    assert (
        values.get("current_date", runtime.context.current_date)
        == runtime.context.current_date
    )
    with runtime.store._transaction(write=True) as db:
        db.execute("DELETE FROM state")
        db.execute("DELETE FROM debates")
        db.execute("DELETE FROM rounds")
        db.execute("DELETE FROM operations")
        for key, value in values.items():
            if key not in {"ticker", "current_date"}:
                runtime.store._write(db, key, value, "fixture", "fixture", uuid4().hex)
        runtime.store._event(db, "fixture", {})


def values(store):
    return {
        key: value
        for key, value in store.read_snapshot().values.items()
        if key not in {"run_id", "schema_version", "created_at", "status"}
    }


def unit_agent(runtime, agent_id):
    spec = AGENT_SPECS[agent_id]
    snapshot = runtime.store.read_snapshot()
    return SimpleNamespace(
        agent_id=agent_id,
        runtime=runtime,
        state=State(),
        messages=[],
        system_prompt="",
        _active_invocation=Invocation(
            uuid4().hex,
            uuid4().hex,
            {key: snapshot.revisions.get(key, 0) for key in spec.output_keys},
        ),
    )


def complete_manager_fixture(hook, agent):
    invocation = agent._active_invocation
    start = hook.store.begin_debate(
        manager_id=hook.spec.agent_id,
        manager_invocation_id=invocation.invocation_id,
        operation_id=uuid4().hex,
    )
    invocation.debate_handle = start.handle
    invocation.expected_revisions = {
        key: start.snapshot.revisions[key] for key in hook.spec.output_keys
    }
    policy = hook.spec.workflow
    for number in range(1, 4):
        snapshot = hook.store.read_snapshot()
        keys = [p.report_key for p in policy.participants] + [policy.history_key]
        hook.store.commit_round(
            debate_handle=start.handle,
            operation_id=uuid4().hex,
            round_number=number,
            contributions={
                p.agent_id: Contribution(
                    f"{p.agent_id} round {number}", uuid4().hex, uuid4().hex
                )
                for p in policy.participants
            },
            expected_revisions={key: snapshot.revisions[key] for key in keys},
        )
    agent.state.set("debate_rounds", 3)
    agent.state.set("debate_phase", "synthesis")
