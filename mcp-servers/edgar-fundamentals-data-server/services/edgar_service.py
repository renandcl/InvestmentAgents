"""SEC EDGAR financial statements from XBRL company facts (spec 006)."""

from __future__ import annotations

import os
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests

from runtime.providers.capture import read_slice, slice_finished, write_slice
from runtime.providers.timecut import (
    NEW_YORK,
    Record,
    admit,
    clamp_date,
    parse_instant,
    public_at_from_date,
)

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
FACTS_SLICE = "companyfacts"
FRESHNESS_DAYS = 120
FORMS = {"10-K": "annual", "10-Q": "quarterly"}
QUARTER_DAYS = 91
SPAN_DAYS = {"Q1": 91, "Q2": 182, "Q3": 273, "FY": 364}
SPAN_TOLERANCE = 20
BALANCE = (
    "CashAndCashEquivalentsAtCarryingValue",
    "MarketableSecuritiesCurrent",
    "AccountsReceivableNetCurrent",
    "InventoryNet",
    "AssetsCurrent",
    "PropertyPlantAndEquipmentNet",
    "Goodwill",
    "Assets",
    "AccountsPayableCurrent",
    "LiabilitiesCurrent",
    "LongTermDebtNoncurrent",
    "Liabilities",
    "RetainedEarningsAccumulatedDeficit",
    "StockholdersEquity",
    "LiabilitiesAndStockholdersEquity",
)
INCOME = (
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "CostOfRevenue",
    "CostOfGoodsAndServicesSold",
    "GrossProfit",
    "ResearchAndDevelopmentExpense",
    "SellingGeneralAndAdministrativeExpense",
    "OperatingExpenses",
    "OperatingIncomeLoss",
    "NonoperatingIncomeExpense",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    "IncomeTaxExpenseBenefit",
    "NetIncomeLoss",
    "EarningsPerShareBasic",
    "EarningsPerShareDiluted",
    "WeightedAverageNumberOfDilutedSharesOutstanding",
)
CASHFLOW = (
    "NetIncomeLoss",
    "DepreciationDepletionAndAmortization",
    "ShareBasedCompensation",
    "NetCashProvidedByUsedInOperatingActivities",
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "NetCashProvidedByUsedInInvestingActivities",
    "PaymentsForRepurchaseOfCommonStock",
    "PaymentsOfDividends",
    "NetCashProvidedByUsedInFinancingActivities",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect",
)
STATEMENTS = {
    "edgar_balance": BALANCE,
    "edgar_cashflow": CASHFLOW,
    "edgar_income": INCOME,
}


def download(ticker: str) -> dict[str, Any]:
    """The company's XBRL facts; SEC asks for a contact User-Agent."""
    headers = {"User-Agent": os.environ["SEC_USER_AGENT"]}
    listing = requests.get(TICKERS_URL, headers=headers, timeout=60)
    listing.raise_for_status()
    cik = next(
        item["cik_str"] for item in listing.json().values() if item["ticker"] == ticker
    )
    facts = requests.get(FACTS_URL.format(cik=cik), headers=headers, timeout=60)
    facts.raise_for_status()
    return facts.json()


def fetch(request: dict[str, Any], output: Path) -> None:
    if not slice_finished(output, FACTS_SLICE):
        write_slice(output, FACTS_SLICE, download(request["ticker"]))


def _facts(companyfacts: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    gaap = companyfacts["facts"].get("us-gaap", {})
    return {
        concept: next(iter(gaap[concept]["units"].values()))
        for concepts in STATEMENTS.values()
        for concept in concepts
        if concept in gaap
    }


def _filings(facts: dict[str, list[dict[str, Any]]]) -> tuple[dict[str, Any], int]:
    filings: dict[str, dict[str, Any]] = {}
    invalid = set()
    for rows in facts.values():
        for row in rows:
            if row.get("form") not in FORMS:
                continue
            try:
                date.fromisoformat(row.get("filed", ""))
            except ValueError:
                invalid.add(row["accn"])
                continue
            filing = filings.setdefault(row["accn"], {**row})
            filing["end"] = max(filing["end"], row["end"])
    return {key: value for key, value in filings.items() if key not in invalid}, len(
        invalid
    )


def _duration(row: dict[str, Any]) -> int:
    return (date.fromisoformat(row["end"]) - date.fromisoformat(row["start"])).days


def _statement(
    facts: dict[str, list[dict[str, Any]]],
    concepts: tuple[str, ...],
    accession: str,
    filing: dict[str, Any],
    span_days: int | None,
) -> dict[str, Any]:
    """One filing's own period: every duration fact shares one start."""
    rows = {
        concept: [
            row
            for row in facts.get(concept, [])
            if row["accn"] == accession and row["end"] == filing["end"]
        ]
        for concept in concepts
    }
    starts = Counter(
        row["start"]
        for found in rows.values()
        for row in found
        if "start" in row
        and span_days is not None
        and abs(_duration(row) - span_days) <= SPAN_TOLERANCE
    )
    start = min(starts, key=lambda day: (-starts[day], day)) if starts else None
    values: dict[str, Any] = {"Period Start": start} if start else {}
    for concept, found in rows.items():
        match = [row for row in found if row.get("start") == start]
        if match:
            values[concept] = match[0]["val"]
    return values if len(values) > bool(start) else {}


def statements(companyfacts: dict[str, Any]) -> tuple[list[Record], int]:
    facts = _facts(companyfacts)
    filings, dropped = _filings(facts)
    records = []
    for accession, filing in sorted(filings.items()):
        freq = FORMS[filing["form"]]
        for source, concepts in STATEMENTS.items():
            # 10-Q income is quarterly; cash flow and 10-Ks use the fiscal year to date.
            span = SPAN_DAYS.get(filing.get("fp"))
            if freq == "quarterly" and source == "edgar_income":
                span = QUARTER_DAYS
            if source == "edgar_balance":
                span = None
            values = _statement(facts, concepts, accession, filing, span)
            if not values:
                continue
            payload = {
                "Form": filing["form"],
                "Fiscal Year": filing.get("fy"),
                "Fiscal Period": filing.get("fp"),
                "Report Date": filing["end"],
                "Publish Date": filing["filed"],
                "Accession": accession,
                **values,
            }
            public_at = public_at_from_date(date.fromisoformat(filing["filed"]))
            identifier = f"{freq}|{filing['end']}|{filing['filed']}"
            records.append(Record(identifier, public_at, source, payload))
    return records, dropped


def _records(raw: Path) -> tuple[list[Record], int]:
    return statements(read_slice(raw, FACTS_SLICE))


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    return _records(raw)[0]


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    """The latest admitted statement must be at most 120 days before the cutoff."""
    records, dropped = _records(raw)
    entries: dict[str, dict[str, Any]] = {}
    for candidate in request["candidates"]:
        cutoff = parse_instant(candidate["cutoff"])
        required = cutoff.astimezone(NEW_YORK) - timedelta(days=FRESHNESS_DAYS)
        entries[candidate["date"]] = {}
        for source in STATEMENTS:
            published = sorted(
                record.payload["Publish Date"]
                for record in records
                if record.source == source and record.public_at <= cutoff
            )
            latest = published[-1] if published else None
            entries[candidate["date"]][source] = {
                "reachable": True,
                "records": len(published),
                "truncated": False,
                "earliest_reached": published[0] if published else None,
                "latest_reached": latest,
                "required_start": required.date().isoformat(),
                "coverage_rule_met": latest is not None
                and latest >= required.date().isoformat(),
                "dropped_rows": dropped,
            }
    return entries


DESCRIPTIONS = {
    "edgar_balance": "balance sheet",
    "edgar_cashflow": "cash flow statement",
    "edgar_income": "income statement",
}


def serve(
    copy: FrozenCopy, tool: str, source: str, ticker: str, freq: str, curr_date: str
) -> str:
    """The latest admitted 10-K (annual) or 10-Q (quarterly) filed by curr_date."""
    arguments = {"ticker": ticker, "freq": freq, "curr_date": curr_date}
    if not copy.owns(ticker):
        return copy.miss(tool, arguments, "other_ticker")
    day, notes = clamp_date(date.fromisoformat(curr_date), copy.binding.cutoff)
    records = [
        record
        for record in copy.records(source)
        if admit(record.public_at, copy.binding.cutoff)
        and record.id.startswith(f"{freq}|")
        and record.payload["Publish Date"] <= day.isoformat()
    ]
    if not records:
        return copy.miss(tool, arguments, "no_records", notes)
    latest = max(
        records,
        key=lambda record: (
            record.payload["Publish Date"],
            record.payload["Report Date"],
        ),
    )
    lines = "\n".join(f"{field}: {value}" for field, value in latest.payload.items())
    name = DESCRIPTIONS[source]
    heading = f"## {freq} {name} for {copy.binding.ticker} filed on {latest.payload['Publish Date']}:"
    return "\n".join(
        [
            *notes,
            heading,
            lines,
            "",
            "Values are US GAAP facts as reported in the SEC filing, in USD"
            " (per-share values in USD per share, share counts in shares).",
        ]
    )
