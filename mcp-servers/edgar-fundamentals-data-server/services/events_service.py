"""SEC EDGAR 8-K company events (spec 008)."""

from __future__ import annotations

import html
import re
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from runtime.providers.capture import read_slice, slice_finished, write_slice
from runtime.providers.timecut import Record, clamp

from .filings_service import (
    ARCHIVE_URL,
    LOOKBACK_DAYS,
    SUBMISSIONS_SLICE,
    accepted,
    filings,
    get,
    wanted,
)

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

SOURCE = "form8k_events"
TOOL = "get_company_filings"
EVENT_FORMS = ("8-K",)
FILING_CAP = 3
TEXT_CAP = 6000
EXHIBIT = re.compile(
    r'<a href="([^"]+\.htm)"[^>]*>[^<]*</a></td>\s*<td[^>]*>EX-99[^<]*</td>', re.I
)
FIRST_ITEM = re.compile(r"\bItem \d\.\d\d\b")
HIDDEN = re.compile(r"<(head|style|script|ix:header)\b.*?</\1>", re.I | re.S)
ITEMS = {
    "1.01": "Entry into a Material Definitive Agreement",
    "1.02": "Termination of a Material Definitive Agreement",
    "1.03": "Bankruptcy or Receivership",
    "1.04": "Mine Safety",
    "1.05": "Material Cybersecurity Incidents",
    "2.01": "Completion of Acquisition or Disposition of Assets",
    "2.02": "Results of Operations and Financial Condition",
    "2.03": "Creation of a Direct Financial Obligation",
    "2.04": "Triggering Events That Accelerate a Direct Financial Obligation",
    "2.05": "Costs Associated with Exit or Disposal Activities",
    "2.06": "Material Impairments",
    "3.01": "Notice of Delisting or Failure to Satisfy a Listing Rule",
    "3.02": "Unregistered Sales of Equity Securities",
    "3.03": "Material Modification to Rights of Security Holders",
    "4.01": "Changes in Registrant's Certifying Accountant",
    "4.02": "Non-Reliance on Previously Issued Financial Statements",
    "5.01": "Changes in Control of Registrant",
    "5.02": "Departure or Appointment of Directors or Officers",
    "5.03": "Amendments to Articles of Incorporation or Bylaws",
    "5.04": "Temporary Suspension of Trading Under Employee Benefit Plans",
    "5.05": "Amendments to the Code of Ethics",
    "5.06": "Change in Shell Company Status",
    "5.07": "Submission of Matters to a Vote of Security Holders",
    "5.08": "Shareholder Director Nominations",
    "7.01": "Regulation FD Disclosure",
    "8.01": "Other Events",
    "9.01": "Financial Statements and Exhibits",
}


def fetch(request: dict[str, Any], output: Path) -> None:
    """Store each 8-K's primary document and the exhibits its index types EX-99."""
    cik = read_slice(output, "companyfacts")["cik"]
    for filing in filings(output, EVENT_FORMS):
        accession = filing["accessionNumber"]
        name = f"8k-{accession}"
        if slice_finished(output, name) or not wanted(filing, request["candidates"]):
            continue
        folder = accession.replace("-", "")
        index = get(
            ARCHIVE_URL.format(cik=cik, folder=folder, name=f"{accession}-index.htm")
        )
        primary = filing["primaryDocument"]
        url = ARCHIVE_URL.format(cik=cik, folder=folder, name=primary)
        exhibits = [
            get(f"https://www.sec.gov{href}").text
            for href in EXHIBIT.findall(index.text)
        ]
        document = {"index": index.text, "primary": get(url).text, "exhibits": exhibits}
        write_slice(output, name, document)


def plain(page: str) -> str:
    return " ".join(
        html.unescape(re.sub(r"<[^>]+>", " ", HIDDEN.sub(" ", page))).split()
    )


def text(document: dict[str, Any]) -> str:
    """The 8-K from its first item, skipping the cover page, then each exhibit."""
    primary = plain(document["primary"])
    first = FIRST_ITEM.search(primary)
    pages = [primary[first.start() if first else 0 :]]
    return "\n\n".join(pages + [plain(page) for page in document["exhibits"]])


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    if not slice_finished(raw, SUBMISSIONS_SLICE):
        return []
    records = []
    for filing in filings(raw, EVENT_FORMS):
        name = f"8k-{filing['accessionNumber']}"
        if not slice_finished(raw, name):
            continue
        codes = [code for code in filing["items"].split(",") if code]
        payload = {
            "Accession": filing["accessionNumber"],
            "Items": [f"{code} {ITEMS.get(code, 'Unlisted item')}" for code in codes],
            "Text": text(read_slice(raw, name)),
        }
        records.append(
            Record(filing["accessionNumber"], accepted(filing), SOURCE, payload)
        )
    return records


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    reachable = slice_finished(raw, SUBMISSIONS_SLICE)
    return {
        candidate["date"]: {
            SOURCE: {"reachable": reachable, "coverage_rule_met": reachable}
        }
        for candidate in request["candidates"]
    }


def serve(copy: FrozenCopy, ticker: str, start_date: str, end_date: str) -> str:
    """The newest 8-K filings accepted in the window, each cut to its first 6,000 characters."""
    arguments = {"ticker": ticker, "start_date": start_date, "end_date": end_date}
    if not copy.owns(ticker):
        return copy.miss(TOOL, arguments, "other_ticker")
    window = clamp(
        date.fromisoformat(start_date),
        date.fromisoformat(end_date),
        copy.binding.cutoff,
        LOOKBACK_DAYS,
    )
    if window.miss_reason in ("invalid_window", "after_cutoff"):
        return copy.miss(TOOL, arguments, window.miss_reason)
    if window.miss_reason:
        copy.miss(TOOL, arguments, window.miss_reason)
    events = copy.window(SOURCE, window)[:FILING_CAP]
    if not events:
        return copy.miss(TOOL, arguments, "no_records", window.notes)
    output = [
        *window.notes,
        f"## 8-K filings for {copy.binding.ticker} accepted from {window.start}"
        f" to {window.end}",
    ]
    for event in events:
        text = event.payload["Text"]
        output += [
            f"\n### 8-K accepted {event.public_at:%Y-%m-%d %H:%M} UTC",
            "Items: " + "; ".join(event.payload["Items"]),
            text[:TEXT_CAP],
        ]
        if len(text) > TEXT_CAP:
            output.append(
                f"Note: text cut at {TEXT_CAP:,} of {len(text):,} characters."
            )
    return "\n".join(output) + "\n"
