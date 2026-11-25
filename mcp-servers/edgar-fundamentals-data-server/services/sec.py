"""SEC requests and the filing index shared by the EDGAR sources (specs 006 and 008)."""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import requests

from runtime.providers.capture import read_slice, slice_finished, write_slice
from runtime.providers.timecut import NEW_YORK, Record, parse_instant

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
PAGE_URL = "https://data.sec.gov/submissions/{name}"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/{name}"
CIK_SLICE = "cik"
SUBMISSIONS_SLICE = "submissions"
LOOKBACK_DAYS = 30
PAUSE_SECONDS = 0.12


def get(url: str) -> requests.Response:
    """SEC fair access: a contact User-Agent and at most 10 requests per second."""
    time.sleep(PAUSE_SECONDS)
    headers = {"User-Agent": os.environ["SEC_USER_AGENT"]}
    response = requests.get(url, headers=headers, timeout=60)
    response.raise_for_status()
    return response


def cik(ticker: str, output: Path) -> int:
    """The company's SEC number, looked up once per capture."""
    if not slice_finished(output, CIK_SLICE):
        listing = get(TICKERS_URL).json().values()
        number = next(item["cik_str"] for item in listing if item["ticker"] == ticker)
        write_slice(output, CIK_SLICE, {"cik": number})
    return read_slice(output, CIK_SLICE)["cik"]


def pages(raw: Path, candidates: list[dict[str, str]]) -> list[str]:
    """Older index pages whose filing dates overlap a candidate's lookback."""
    if not candidates:
        return []
    cutoffs = [parse_instant(c["cutoff"]) for c in candidates]
    first = (min(cutoffs) - timedelta(days=LOOKBACK_DAYS)).date().isoformat()
    last = max(cutoffs).date().isoformat()
    return [
        page["name"]
        for page in read_slice(raw, SUBMISSIONS_SLICE)["filings"].get("files", [])
        if page["filingTo"] >= first and page["filingFrom"] <= last
    ]


def fetch_submissions(request: dict[str, Any], output: Path) -> int:
    number = cik(request["ticker"], output)
    if not slice_finished(output, SUBMISSIONS_SLICE):
        index = get(SUBMISSIONS_URL.format(cik=number)).json()
        write_slice(output, SUBMISSIONS_SLICE, index)
    for name in pages(output, request["candidates"]):
        if not slice_finished(output, name):
            write_slice(output, name, get(PAGE_URL.format(name=name)).json())
    return number


def indexed(raw: Path, candidates: list[dict[str, str]]) -> bool:
    """The main index and every older page these candidates need were captured."""
    return slice_finished(raw, SUBMISSIONS_SLICE) and all(
        slice_finished(raw, name) for name in pages(raw, candidates)
    )


def filings(raw: Path, forms: tuple[str, ...]) -> list[dict[str, Any]]:
    """Recent and captured older index rows of these forms, once per accession."""
    if not slice_finished(raw, SUBMISSIONS_SLICE):
        return []
    index = read_slice(raw, SUBMISSIONS_SLICE)["filings"]
    tables = [index["recent"]] + [
        read_slice(raw, page["name"])
        for page in index.get("files", [])
        if slice_finished(raw, page["name"])
    ]
    rows = {}
    for table in tables:
        for values in zip(*table.values()):
            row = dict(zip(table, values))
            rows.setdefault(row["accessionNumber"], row)
    return [row for row in rows.values() if row["form"] in forms]


def captured(raw: Path, request: dict[str, Any], name: str, filing: dict) -> bool:
    """A wanted filing must be captured; build fails rather than freeze a gap."""
    if slice_finished(raw, name):
        return True
    if wanted(filing, request.get("candidates", [])):
        raise ValueError(f"{name} was not captured; resume the capture")
    return False


def accepted(filing: dict[str, Any]) -> datetime:
    return parse_instant(filing["acceptanceDateTime"][:19] + "Z")


def wanted(filing: dict[str, Any], candidates: list[dict[str, str]]) -> bool:
    instant = accepted(filing)
    return any(
        timedelta(0) <= parse_instant(c["cutoff"]) - instant <= timedelta(LOOKBACK_DAYS)
        for c in candidates
    )


def archive(number: int, accession: str, name: str) -> str:
    return ARCHIVE_URL.format(cik=number, folder=accession.replace("-", ""), name=name)


def coverage(
    request: dict[str, Any], raw: Path, source: str, records: list[Record]
) -> dict[str, dict[str, Any]]:
    """The index must be reachable; a window with no filing is reachable but empty."""
    entries = {}
    for candidate in request["candidates"]:
        reachable = indexed(raw, [candidate])
        cutoff = parse_instant(candidate["cutoff"])
        start = cutoff - timedelta(days=LOOKBACK_DAYS)
        admitted = [r for r in records if start <= r.public_at <= cutoff]
        entries[candidate["date"]] = {
            source: {
                "reachable": reachable,
                "records": len(admitted),
                "required_start": start.astimezone(NEW_YORK).date().isoformat(),
                "coverage_rule_met": reachable,
            }
        }
    return entries
