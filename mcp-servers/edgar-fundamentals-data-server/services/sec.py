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


def fetch_submissions(ticker: str, output: Path) -> int:
    number = cik(ticker, output)
    if not slice_finished(output, SUBMISSIONS_SLICE):
        index = get(SUBMISSIONS_URL.format(cik=number)).json()
        write_slice(output, SUBMISSIONS_SLICE, index)
    return number


def filings(raw: Path, forms: tuple[str, ...]) -> list[dict[str, Any]]:
    if not slice_finished(raw, SUBMISSIONS_SLICE):
        return []
    recent = read_slice(raw, SUBMISSIONS_SLICE)["filings"]["recent"]
    rows = [dict(zip(recent, values)) for values in zip(*recent.values())]
    return [row for row in rows if row["form"] in forms]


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
    reachable = slice_finished(raw, SUBMISSIONS_SLICE)
    entries = {}
    for candidate in request["candidates"]:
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
