"""SEC EDGAR Form 4 insider transactions (spec 008)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree

from runtime.providers.capture import read_slice, slice_finished, write_slice
from runtime.providers.timecut import Record, clamp, clamp_date

from . import sec

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

INSIDER_FORMS = ("4", "4/A")
SOURCE = "form4_transactions"
TOOL = "get_insider_transactions"
RECORD_CAP = 100
CODES = {
    "A": "grant or award, not a purchase",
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
    "M": "RSU vesting or option exercise, not a purchase",
    "O": "exercise of an out-of-the-money derivative",
    "P": "open-market or private purchase, the only buying code",
    "S": "open-market or private sale",
    "U": "disposition in a change-of-control tender",
    "W": "acquisition or disposition by will",
    "X": "exercise of an in-the-money derivative",
    "Z": "deposit into or withdrawal from a voting trust",
}


def fetch(request: dict[str, Any], output: Path) -> None:
    number = sec.fetch_submissions(request, output)
    for filing in sec.filings(output, INSIDER_FORMS):
        name = f"form4-{filing['accessionNumber']}"
        if slice_finished(output, name) or not sec.wanted(
            filing, request["candidates"]
        ):
            continue
        document = filing["primaryDocument"].split("/")[-1]
        url = sec.archive(number, filing["accessionNumber"], document)
        write_slice(output, name, {"xml": sec.get(url).text})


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


def transactions(filing: dict[str, Any], xml: str, issuer: int) -> list[Record]:
    """One record per transaction line in the issuer's own stock, with footnotes."""
    root = ElementTree.fromstring(xml)
    if int(_text(root, "issuer/issuerCik") or 0) != issuer:
        return []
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
            records.append(Record(identifier, sec.accepted(filing), SOURCE, payload))
    return records


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    records: list[Record] = []
    found = sec.filings(raw, INSIDER_FORMS)
    issuer = read_slice(raw, sec.CIK_SLICE)["cik"] if found else 0
    for filing in found:
        name = f"form4-{filing['accessionNumber']}"
        if sec.captured(raw, request, name, filing):
            records += transactions(filing, read_slice(raw, name)["xml"], issuer)
    return records


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    return sec.coverage(request, raw, SOURCE, normalize(request, raw))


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
    if not copy.has(SOURCE):
        return copy.miss(TOOL, arguments, "source_missing")
    day, notes = clamp_date(date.fromisoformat(curr_date), copy.binding.cutoff)
    start = day - timedelta(days=sec.LOOKBACK_DAYS - 1)
    window = clamp(start, day, copy.binding.cutoff, sec.LOOKBACK_DAYS)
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
