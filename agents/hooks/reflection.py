"""Outcome grading, reflection prompts and lessons (spec 010 RM-004 to RM-006)."""

from __future__ import annotations

import re
from pathlib import Path

from agents.hooks.contracts import ContractError

PROMPT = (Path(__file__).parent / "reflection_prompt.txt").read_text(encoding="utf-8")
DEFAULT_BAND = 0.02
PREFIX = r"^[#>*_ \t]*"
FIELD = r"[*_]*:[*_]*[ \t]*([^\n]*?)[*_ \t]*$"
CLOSING = re.compile(rf"{PREFIX}Situation{FIELD}\n+{PREFIX}Lesson{FIELD}", re.MULTILINE)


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
    situation, text = match.groups() if match else ("", "")
    if not situation or not text:
        raise ContractError("Reflection did not end with its situation and lesson")
    return f"{ticker} {date} | {situation} | excess {excess_return:+.2%} | {grade} | lesson: {text}"
