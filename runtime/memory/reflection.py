"""Run-start reflection on the decision whose outcome just became public (spec 010)."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from typing import TYPE_CHECKING

from openai import AsyncOpenAI

from agents.hooks.contracts import ContractError
from agents.hooks.outcome import OutcomeLabel, classify_report
from agents.hooks.reflection import is_right, lesson, render_reflection
from agents.hooks.specs import AGENT_SPECS, SITUATION
from runtime.core.context import (
    Configuration,
    MemoryMode,
    MemoryStyle,
    contained,
    validate_run_id,
)
from runtime.providers.dataset import load_manifest
from runtime.providers.outcomes import load_outcome

if TYPE_CHECKING:
    from runtime.execution.lifecycle import RunRuntime

LOGGER = logging.getLogger(__name__)
REFLECTION_ATTEMPTS = 2

REFLECTING_AGENTS = {
    "bull_researcher": "RESEARCHERS",
    "bear_researcher": "RESEARCHERS",
    "research_manager": "RESEARCHERS",
    "trader": "TRADERS",
    "risk_manager": "RISK_MANAGERS",
    "single_agent": "INVESTMENT_MANAGER",
}
NO_SITUATION = "Not reported separately; the analysis under review holds its evidence."
THINKING = re.compile(r"<think>.*?</think>", re.DOTALL)


async def complete(
    runtime: RunRuntime, agent_id: str, prompt: str, attempt: int
) -> str:
    """Ask the agent's own model once and commit the call's usage."""
    settings = runtime.config.model_for(REFLECTING_AGENTS[agent_id])
    started = time.monotonic()
    usage, error = None, None
    try:
        async with AsyncOpenAI(**settings.client_args) as client:
            response = await client.chat.completions.create(
                model=settings.model_id,
                messages=[{"role": "user", "content": prompt}],
                **settings.params,
            )
        usage = response.usage
    except Exception as caught:
        error = type(caught).__name__
        raise
    finally:
        details = usage.prompt_tokens_details if usage else None
        runtime.store.record_usage(
            agent_id=agent_id,
            invocation_id=None,
            attempt=attempt,
            model_id=settings.model_id,
            service_tier=settings.service_tier,
            input_tokens=usage.prompt_tokens if usage else None,
            output_tokens=usage.completion_tokens if usage else None,
            cached_tokens=(details.cached_tokens or 0) if details else 0,
            seconds=time.monotonic() - started,
            error=error,
        )
    return THINKING.sub("", response.choices[0].message.content or "")


def source_date(runtime: RunRuntime) -> str | None:
    """The study date two dates back, whose exit close the run's cutoff admits."""
    manifest = load_manifest(runtime.dataset.dataset_dir, runtime.dataset.dataset_hash)
    dates = [item["date"] for item in manifest["dates"]]
    index = dates.index(runtime.context.current_date)
    return dates[index - 2] if index >= 2 else None


def source_state(runtime: RunRuntime, date: str) -> dict[str, str] | None:
    """Final state of the eligible REFLECT run for `date` (spec 005 PM-003 rules)."""
    context = runtime.context
    found: tuple[str, dict[str, str]] | None = None
    for root in sorted(context.output_root.iterdir()):
        try:
            validate_run_id(root.name)
        except ValueError:
            continue
        database = contained(context.output_root, root.name, "run.sqlite3")
        if root.name == context.run_id or not database.is_file():
            continue
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            try:
                row = db.execute(
                    "SELECT identity,config,status,finished_at FROM run"
                    " WHERE singleton=1"
                ).fetchone()
            except sqlite3.OperationalError as error:
                if "no such table: run" not in str(error):
                    raise
                row = None
            if row is None:
                continue  # Interrupted initialization: an uncommitted attempt.
            identity, config = json.loads(row[0]), json.loads(row[1])
            if (
                row[2] != "SUCCEEDED"
                or config.get("memory_mode") != MemoryMode.PERSISTENT
                or config.get("memory_style") != MemoryStyle.REFLECT
                or config.get("configuration", Configuration.A1.value)
                != runtime.config.configuration.value
                or config.get("dataset_hash") != runtime.dataset.dataset_hash
                or identity["ticker"] != context.ticker
                or identity["current_date"] != date
                or row[3] > context.created_at
                or (found and found[0] > row[3])
            ):
                continue
            values = dict(db.execute("SELECT key,value FROM state").fetchall())
            if values.get("investment_manager_report"):
                found = (row[3], values)
    return found[1] if found else None


async def reflect(runtime: RunRuntime) -> None:
    """Grade the source decision and store one lesson per memory agent."""
    if runtime.config.memory_style != MemoryStyle.REFLECT:
        return
    date = source_date(runtime)
    state = source_state(runtime, date) if date else None
    if state is None:
        return
    decision = classify_report(state["investment_manager_report"]).label
    if decision == OutcomeLabel.FAILURE:
        return
    ticker = runtime.context.ticker
    outcome = load_outcome(
        runtime.dataset.dataset_dir,
        runtime.dataset.dataset_hash,
        runtime.dataset.ticker,
        date,
        runtime.context.current_date,
    )
    grade = "right" if is_right(decision, outcome.excess_return) else "wrong"
    for agent_id in REFLECTING_AGENTS:
        spec = AGENT_SPECS[agent_id]
        report = state.get(spec.output_keys[0])
        if not report:
            continue  # The agent did not run for D: nothing to reflect on.
        # Only the analyst reports this agent's contract reads; A0 has none.
        situation = "\n\n".join(
            f"{label}: {state.get(key)}"
            for label, key in SITUATION
            if key.endswith("_report") and (label, key) in spec.memory.query_fields
        )
        prompt = render_reflection(
            role=agent_id.replace("_", " "),
            ticker=ticker,
            date=date,
            exit_date=outcome.exit_date,
            decision=decision,
            ticker_return=outcome.ticker_return,
            benchmark_return=outcome.benchmark_return,
            excess_return=outcome.excess_return,
            grade=grade,
            situation=situation or NO_SITUATION,
            report=report,
        )
        text = None
        for attempt in range(1, REFLECTION_ATTEMPTS + 1):
            reply = await complete(runtime, agent_id, prompt, attempt)
            try:
                text = lesson(reply, ticker, date, outcome.excess_return, grade)
                break
            except ContractError:
                LOGGER.warning(
                    "%s reflection attempt %d lacks its closing lines; reply: %r",
                    agent_id,
                    attempt,
                    reply,
                )
        if text is not None:
            runtime.memory_for(agent_id).add_lesson(text, ticker, date)
        runtime.store.record_reflection(
            {
                "agent_id": agent_id,
                "date": date,
                "exit_date": outcome.exit_date,
                "decision": decision,
                "excess_return": outcome.excess_return,
                "grade": grade,
                "lesson": text,
                "reply": reply,
            }
        )
