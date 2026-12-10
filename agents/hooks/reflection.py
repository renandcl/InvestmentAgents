"""Outcome grading, reflection prompts and lessons (spec 010 RM-004 to RM-006)."""

from __future__ import annotations

import re
from pathlib import Path

from agents.hooks.contracts import ContractError

PROMPT = (Path(__file__).parent / "reflection_prompt.txt").read_text(encoding="utf-8")
DEFAULT_BAND = 0.02
DECISION = re.compile(r"\b(BUY|SELL|HOLD|REJECTED|REJECT)\b")
CLOSING = re.compile(r"^Situation:\s*(\S.*)\n+Lesson:\s*(\S.*)\s*$", re.MULTILINE)


def parse_decision(report: str) -> str | None:
    """Return the last decision word in a final report, or None when unparsed."""
    found = DECISION.findall(report)
    return {"REJECT": "REJECTED"}.get(found[-1], found[-1]) if found else None


def is_right(decision: str, excess_return: float, band: float = DEFAULT_BAND) -> bool:
    if decision == "BUY":
        return excess_return > 0
    if decision == "SELL":
        return excess_return < 0
    return abs(excess_return) <= band


def render_reflection(**fields: object) -> str:
    return PROMPT.format(**fields)


def lesson(
    reflection: str, ticker: str, date: str, excess_return: float, grade: str
) -> str:
    match = CLOSING.search(reflection.strip())
    if match is None:
        raise ContractError("Reflection did not end with its situation and lesson")
    situation, text = match.groups()
    return f"{ticker} {date} | {situation} | excess {excess_return:+.2%} | {grade} | lesson: {text}"
