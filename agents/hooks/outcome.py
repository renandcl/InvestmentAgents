"""The outcome a free-text final report states (spec 009 DL-003, DL-004)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

LABEL = re.compile(r"\b(BUY|SELL|HOLD|REJECT(?:ED)?|NO[- ]GO)\b")
LABEL_LINE = re.compile(rf"\W*{LABEL.pattern}")
ENUM = re.compile(r"BUY\s*/\s*SELL\s*/\s*HOLD(\s*/\s*REJECT(ED)?)?", re.I)
HEADING = re.compile(
    r"(?i)decision|action|recommendation|verdict|result|^\W*final call:"
)
# A line that is only a decision heading; "Price action" and "Earnings results" are not.
DECISION_HEADING = re.compile(
    r"(?i)[\W\d]*(?:(?:final|overall|trading|trade|execution|investment|transaction"
    r"|recommended)\s+)*(?:decision|action|recommendation|verdict)\W*"
)
TITLE_CASE = r"(?-i:(Buy|Sell|Hold|Reject(?:ed)?|No[- ]Go)\b)"
TITLE_CASE_LINE = re.compile(rf"\W*{TITLE_CASE}\W*")
# Not a menu such as "Decision: Buy, Sell, or Hold".
TITLE_CASE_DECISION = re.compile(
    rf"{DECISION_HEADING.pattern}(?<=:)\s*{TITLE_CASE}"
    rf"(?!\s*[,/|]?\s*or\s+(?i:{LABEL.pattern})"
    rf"|\s*[,/|]\s*(?:{TITLE_CASE}|(?i:{LABEL.pattern})\s*(?:[,/|.?]|or\b|$)))"
)
REFUSAL = re.compile(r"(?i)i[’']?m sorry|i can[’']?t|sorry")
OPENING_CHARACTERS = 600


class OutcomeLabel(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"
    ABSTAIN = "ABSTAIN"
    REJECTED = "REJECTED"
    FAILURE = "FAILURE"


@dataclass(frozen=True)
class RunOutcome:
    label: OutcomeLabel
    cause: str


def _stated(label: str, cause: str) -> RunOutcome:
    if label.startswith(("REJECT", "NO")):
        return RunOutcome(OutcomeLabel.REJECTED, cause)
    return RunOutcome(OutcomeLabel(label), cause)


def classify_report(report: str) -> RunOutcome:
    """Read the label under a decision heading, else the opening's only label."""
    if not report:
        return RunOutcome(OutcomeLabel.FAILURE, "missing")
    if REFUSAL.match(report.strip()[:200]):
        return RunOutcome(OutcomeLabel.FAILURE, "refusal")
    body = ENUM.sub(" ", report)
    lines = [line.replace("*", "") for line in body.splitlines() if line.strip()]
    for line in lines:
        if HEADING.search(line) and (match := LABEL.search(line)):
            return _stated(match.group(1), "heading")
    for line, below in zip(lines, lines[1:]):
        if DECISION_HEADING.fullmatch(line) and (match := LABEL_LINE.match(below)):
            return _stated(match.group(1), "heading")
    matches = [match for line in lines if (match := TITLE_CASE_DECISION.match(line))]
    matches += [
        match
        for line, below, after in zip(lines, lines[1:], [*lines[2:], ""])
        if DECISION_HEADING.fullmatch(line)
        and (match := TITLE_CASE_LINE.fullmatch(below))
        and not TITLE_CASE_LINE.fullmatch(after)
    ]
    decisions = {_stated(match.group(1).upper(), "heading") for match in matches}
    if len(decisions) == 1:
        return decisions.pop()
    opening = LABEL.findall(body[:OPENING_CHARACTERS])
    found = {_stated(label, "opening") for label in opening}
    if len(found) == 1:
        return found.pop()
    return RunOutcome(OutcomeLabel.FAILURE, "ambiguous" if found else "unparsed")
