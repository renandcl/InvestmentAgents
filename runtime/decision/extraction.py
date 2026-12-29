"""Typed evidence from the four analyst reports (spec 009 DL-009)."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agents.hooks.contracts import ContractError
from runtime.decision.contracts import Evidence, Signals
from runtime.decision.structured import structured

if TYPE_CHECKING:
    from runtime.execution.lifecycle import RunRuntime

PROMPT = (Path(__file__).parent / "extraction_prompt.txt").read_text(encoding="utf-8")
REPORT_KEYS = {
    "fundamentals": "fundamentals_analyst_report",
    "market": "market_analyst_report",
    "news": "news_analyst_report",
    "social": "social_analyst_report",
}


async def extract_evidence(
    runtime: RunRuntime, state: Mapping[str, str], **params: Any
) -> Evidence:
    reports = {source: state[key] for source, key in REPORT_KEYS.items()}
    prompt = PROMPT.format(
        ticker=runtime.context.ticker, date=runtime.context.current_date, **reports
    )
    signals = await structured(runtime, "evidence_extractor", Signals, prompt, **params)
    if signals is None:
        raise ContractError("The evidence reply failed its schema twice")
    hashes = {
        source: hashlib.sha256(report.encode("utf-8")).hexdigest()
        for source, report in reports.items()
    }
    return Evidence(signals=signals, report_hashes=hashes)
