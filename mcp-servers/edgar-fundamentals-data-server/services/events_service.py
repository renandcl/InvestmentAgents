"""SEC EDGAR 8-K company events (spec 008)."""

from __future__ import annotations

import html
import re
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from runtime.providers.capture import read_slice, slice_finished, write_slice
from runtime.providers.timecut import Record, clamp, clamp_date

from . import sec

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

SOURCE = "form8k_events"
TOOL = "get_company_filings"
EVENT_FORMS = ("8-K",)
FILING_CAP = 3
TEXT_CAP = 6000
EXHIBIT = re.compile(
    r'<a href="([^"]+\.(?:html?|txt))"[^>]*>[^<]*</a></td>\s*<td[^>]*>EX-99[^<]*</td>',
    re.I,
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
    number = sec.fetch_submissions(request, output)
    for filing in sec.filings(output, EVENT_FORMS):
        accession = filing["accessionNumber"]
        name = f"8k-{accession}"
        if slice_finished(output, name) or not sec.wanted(
            filing, request["candidates"]
        ):
            continue
        index = sec.get(sec.archive(number, accession, f"{accession}-index.htm"))
        primary = sec.get(sec.archive(number, accession, filing["primaryDocument"]))
        exhibits = [
            {"href": href, "text": sec.get(f"https://www.sec.gov{href}").text}
            for href in EXHIBIT.findall(index.text)
        ]
        document = {"index": index.text, "primary": primary.text, "exhibits": exhibits}
        write_slice(output, name, document)


def plain(page: str) -> str:
    return " ".join(
        html.unescape(re.sub(r"<[^>]+>", " ", HIDDEN.sub(" ", page))).split()
    )


def exhibit(page: str | dict[str, str]) -> str:
    """Strip markup from HTML exhibits only; plain text keeps its < and > signs."""
    if isinstance(page, str):  # captures that predate .txt exhibits hold HTML only
        return plain(page)
    if page["href"].lower().endswith(".txt"):
        return " ".join(page["text"].split())
    return plain(page["text"])


def text(document: dict[str, Any]) -> str:
    """The 8-K from its first item, skipping the cover page, then each exhibit."""
    primary = plain(document["primary"])
    first = FIRST_ITEM.search(primary)
    pages = [primary[first.start() if first else 0 :]]
    return "\n\n".join(pages + [exhibit(page) for page in document["exhibits"]])


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    records = []
    for filing in sec.filings(raw, EVENT_FORMS):
        name = f"8k-{filing['accessionNumber']}"
        if not sec.captured(raw, request, name, filing):
            continue
        codes = [code for code in filing["items"].split(",") if code]
        payload = {
            "Accession": filing["accessionNumber"],
            "Items": [f"{code} {ITEMS.get(code, 'Unlisted item')}" for code in codes],
            "Text": text(read_slice(raw, name)),
        }
        records.append(
            Record(filing["accessionNumber"], sec.accepted(filing), SOURCE, payload)
        )
    return records


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    return sec.coverage(request, raw, SOURCE, normalize(request, raw))


def serve(copy: FrozenCopy, ticker: str, end_date: str) -> str:
    """The newest 8-K filings accepted in the 30 days through end_date, each cut to 6,000 characters."""
    arguments = {"ticker": ticker, "end_date": end_date}
    if not copy.owns(ticker):
        return copy.miss(TOOL, arguments, "other_ticker")
    if not copy.has(SOURCE):
        return copy.miss(TOOL, arguments, "source_missing")
    day, notes = clamp_date(date.fromisoformat(end_date), copy.binding.cutoff)
    start = day - timedelta(days=sec.LOOKBACK_DAYS - 1)
    window = clamp(start, day, copy.binding.cutoff, sec.LOOKBACK_DAYS)
    notes = (*notes, *window.notes)
    if window.miss_reason:
        copy.miss(TOOL, arguments, window.miss_reason)
    events = copy.window(SOURCE, window)[:FILING_CAP]
    if not events:
        return copy.miss(TOOL, arguments, "no_records", notes)
    output = [
        *notes,
        f"## 8-K filings for {copy.binding.ticker} accepted from {window.start}"
        f" to {window.end}",
    ]
    for event in events:
        body = event.payload["Text"]
        output += [
            f"\n### 8-K accepted {event.public_at:%Y-%m-%d %H:%M} UTC",
            "Items: " + "; ".join(event.payload["Items"]),
            body[:TEXT_CAP],
        ]
        if len(body) > TEXT_CAP:
            output.append(
                f"Note: text cut at {TEXT_CAP:,} of {len(body):,} characters."
            )
    return "\n".join(output) + "\n"
