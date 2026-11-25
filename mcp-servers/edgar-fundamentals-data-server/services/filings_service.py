"""SEC EDGAR Form 4 insider transactions (spec 008)."""

from __future__ import annotations

import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree

import requests

from runtime.providers.capture import read_slice, slice_finished, write_slice
from runtime.providers.timecut import Record, clamp, clamp_date, parse_instant

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/{name}"
SUBMISSIONS_SLICE = "submissions"
INSIDER_FORMS = ("4", "4/A")
SOURCE = "form4_transactions"
TOOL = "get_insider_transactions"
LOOKBACK_DAYS = 30
PAUSE_SECONDS = 0.12
RECORD_CAP = 100
CODES = {
    "A": "grant or award",
    "C": "conversion of a derivative",
    "D": "disposition to the issuer",
    "E": "expiration of a short derivative",
    "F": "shares withheld for tax or exercise price, not a sale",
    "G": "gift",
    "H": "expiration of a long derivative",
    "I": "discretionary transaction",
    "J": "other acquisition or disposition",
    "K": "equity swap",
    "L": "small acquisition",
    "M": "exercise or conversion of a derivative",
    "O": "exercise of an out-of-the-money derivative",
    "P": "open-market purchase",
    "S": "open-market sale",
    "U": "disposition in a change-of-control tender",
    "W": "acquisition or disposition by will",
    "X": "exercise of an in-the-money derivative",
    "Z": "deposit into or withdrawal from a voting trust",
}


def get(url: str) -> requests.Response:
    """SEC fair access: a contact User-Agent and at most 10 requests per second."""
    time.sleep(PAUSE_SECONDS)
    headers = {"User-Agent": os.environ["SEC_USER_AGENT"]}
    response = requests.get(url, headers=headers, timeout=60)
    response.raise_for_status()
    return response


def accepted(filing: dict[str, Any]) -> datetime:
    return parse_instant(filing["acceptanceDateTime"][:19] + "Z")


def filings(raw: Path, forms: tuple[str, ...]) -> list[dict[str, Any]]:
    recent = read_slice(raw, SUBMISSIONS_SLICE)["filings"]["recent"]
    rows = [dict(zip(recent, values)) for values in zip(*recent.values())]
    return [row for row in rows if row["form"] in forms]


def wanted(filing: dict[str, Any], candidates: list[dict[str, str]]) -> bool:
    instant = accepted(filing)
    return any(
        timedelta(0) <= parse_instant(c["cutoff"]) - instant <= timedelta(LOOKBACK_DAYS)
        for c in candidates
    )


def fetch(request: dict[str, Any], output: Path) -> None:
    cik = read_slice(output, "companyfacts")["cik"]
    if not slice_finished(output, SUBMISSIONS_SLICE):
        index = get(SUBMISSIONS_URL.format(cik=cik)).json()
        write_slice(output, SUBMISSIONS_SLICE, index)
    for filing in filings(output, INSIDER_FORMS):
        name = f"form4-{filing['accessionNumber']}"
        if slice_finished(output, name) or not wanted(filing, request["candidates"]):
            continue
        folder = filing["accessionNumber"].replace("-", "")
        document = filing["primaryDocument"].split("/")[-1]
        url = ARCHIVE_URL.format(cik=cik, folder=folder, name=document)
        write_slice(output, name, {"xml": get(url).text})


def _text(element: ElementTree.Element, path: str) -> str:
    return (element.findtext(path) or "").strip()


def _number(value: str) -> float | None:
    return float(value) if value else None


def _title(owner: ElementTree.Element) -> str:
    role = owner.find("reportingOwnerRelationship")
    if role is None:
        return ""
    if _text(role, "officerTitle"):
        return _text(role, "officerTitle")
    flags = {"isDirector": "Director", "isTenPercentOwner": "10% owner"}
    return ", ".join(
        name for tag, name in flags.items() if _text(role, tag) in ("1", "true")
    )


def transactions(filing: dict[str, Any], xml: str) -> list[Record]:
    """One record per transaction line, with the text of the footnotes it cites."""
    root = ElementTree.fromstring(xml)
    notes = {
        note.get("id"): " ".join(" ".join(note.itertext()).split())
        for note in root.iter("footnote")
    }
    owners = root.findall("reportingOwner")
    owner = "; ".join(_text(o, "reportingOwnerId/rptOwnerName") for o in owners)
    title = "; ".join(filter(None, (_title(o) for o in owners)))
    accession = filing["accessionNumber"]
    records = []
    tables = (
        (False, "nonDerivativeTable/nonDerivativeTransaction"),
        (True, "derivativeTable/derivativeTransaction"),
    )
    for derivative, path in tables:
        for line in root.findall(path):
            cited = sorted({note.get("id") for note in line.iter("footnoteId")})
            amounts = "transactionAmounts/"
            payload = {
                "Accession": accession,
                "Form": filing["form"],
                "Owner": owner,
                "Title": title,
                "Security": _text(line, "securityTitle/value"),
                "Derivative": derivative,
                "Date": _text(line, "transactionDate/value"),
                "Code": _text(line, "transactionCoding/transactionCode"),
                "Shares": _number(_text(line, amounts + "transactionShares/value")),
                "Price": _number(
                    _text(line, amounts + "transactionPricePerShare/value")
                ),
                "Acquired or Disposed": _text(
                    line, amounts + "transactionAcquiredDisposedCode/value"
                ),
                "Held After": _number(
                    _text(
                        line,
                        "postTransactionAmounts/sharesOwnedFollowingTransaction/value",
                    )
                ),
                "Footnotes": [notes[i] for i in cited if i in notes],
            }
            identifier = f"{accession}|{len(records)}"
            records.append(Record(identifier, accepted(filing), SOURCE, payload))
    return records


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    if not slice_finished(raw, SUBMISSIONS_SLICE):
        return []
    records = []
    for filing in filings(raw, INSIDER_FORMS):
        name = f"form4-{filing['accessionNumber']}"
        if slice_finished(raw, name):
            records += transactions(filing, read_slice(raw, name)["xml"])
    return records


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    """The submissions index must be reachable; a window with no filing is empty."""
    reachable = slice_finished(raw, SUBMISSIONS_SLICE)
    return {
        candidate["date"]: {
            SOURCE: {"reachable": reachable, "coverage_rule_met": reachable}
        }
        for candidate in request["candidates"]
    }


def _line(payload: dict[str, Any], numbers: dict[str, int]) -> str:
    code = payload["Code"]
    parts = [f"{payload['Shares']:g} shares" if payload["Shares"] is not None else ""]
    if payload["Price"]:
        parts.append(f"at ${payload['Price']:g}")
    side = {"A": "acquired", "D": "disposed"}.get(payload["Acquired or Disposed"])
    if side:
        parts.append(side)
    if payload["Held After"] is not None:
        parts.append(f"held after {payload['Held After']:g}")
    refs = "".join(f" [{numbers[note]}]" for note in payload["Footnotes"])
    return (
        f"- {payload['Date']} {payload['Security']}: {code}"
        f" ({CODES.get(code, 'unknown code')}) {', '.join(filter(None, parts))}{refs}"
    )


def serve(copy: FrozenCopy, ticker: str, curr_date: str) -> str:
    """Form 4 lines accepted in the 30 days through curr_date, grouped by filing."""
    arguments = {"ticker": ticker, "curr_date": curr_date}
    if not copy.owns(ticker):
        return copy.miss(TOOL, arguments, "other_ticker")
    day, notes = clamp_date(date.fromisoformat(curr_date), copy.binding.cutoff)
    start = day - timedelta(days=LOOKBACK_DAYS - 1)
    window = clamp(start, day, copy.binding.cutoff, LOOKBACK_DAYS)
    notes = (*notes, *window.notes)
    if window.miss_reason:
        copy.miss(TOOL, arguments, window.miss_reason)
    lines = copy.window(SOURCE, window)[:RECORD_CAP]
    if not lines:
        return copy.miss(TOOL, arguments, "no_records", notes)
    filings_seen: dict[str, list[Record]] = {}
    for record in lines:
        filings_seen.setdefault(record.payload["Accession"], []).append(record)
    output = [
        *notes,
        f"## Form 4 insider transactions for {copy.binding.ticker} accepted from"
        f" {window.start} to {window.end}",
    ]
    for records in filings_seen.values():
        records.sort(key=lambda record: int(record.id.rsplit("|", 1)[1]))
        first = records[0]
        footnotes = list(
            dict.fromkeys(n for r in records for n in r.payload["Footnotes"])
        )
        numbers = {note: n for n, note in enumerate(footnotes, 1)}
        amended = " (amendment)" if first.payload["Form"] == "4/A" else ""
        output.append(
            f"\n### Form {first.payload['Form']}{amended} accepted"
            f" {first.public_at:%Y-%m-%d %H:%M} UTC: {first.payload['Owner']}"
            f" ({first.payload['Title'] or 'no title'})"
        )
        output += [_line(record.payload, numbers) for record in records]
        output += [f"[{n}] {note}" for note, n in numbers.items()]
    return "\n".join(output) + "\n"
