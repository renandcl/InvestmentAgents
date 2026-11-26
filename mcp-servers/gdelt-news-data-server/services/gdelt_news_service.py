"""GDELT GKG 2.1 bulk news for the news tool and study dataset (spec 006)."""

from __future__ import annotations

import html
import io
import re
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.error import HTTPError
from urllib.request import urlopen

from runtime.providers.capture import read_slice, slice_finished, write_slice
from runtime.providers.timecut import NEW_YORK, Record, clamp, parse_instant
from runtime.providers.universe import STUDY_COMPANIES

if TYPE_CHECKING:
    from runtime.providers.dataset import FrozenCopy

SOURCE = "gdelt_news"
BULK_URL = "https://data.gdeltproject.org/gdeltv2/{stamp}.gkg.csv.zip"
SLOT_HOURS = range(0, 24, 2)
DOWNLOADS = 8
TIMEOUT_SECONDS = 120
LOOKBACK_DAYS = 7
MAX_RECORDS = 250
TOOL_MAX_RESULTS = 50
EXTRA_NAMES = {"GOOGL": ("Google",), "META": ("Meta",)}
NAMES = {
    ticker: (name, *EXTRA_NAMES.get(ticker, ()))
    for ticker, name in STUDY_COMPANIES.items()
}
TICKER_QUERIES = {
    ticker: "(" + " OR ".join(f'"{n}"' for n in names) + f" OR {ticker})"
    for ticker, names in NAMES.items()
}
TITLE_RULES = {
    ticker: (
        re.compile(r"\b(?:" + "|".join(map(re.escape, names)) + r")\b", re.I),
        re.compile(rf"\b{ticker}\b"),
    )
    for ticker, names in NAMES.items()
}
MACRO_TERMS = (
    "Federal Reserve",
    "inflation",
    "interest rates",
    "recession",
    "tariffs",
    "stock market",
)
MACRO_RULE = re.compile(r"\b(?:" + "|".join(MACRO_TERMS) + r")\b", re.I)
PAGE_TITLE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.S)
STAMP_FORMAT = "%Y%m%d%H%M%S"
SEEN_FORMAT = "%Y%m%dT%H%M%SZ"
MATCH_ORDER = {"both": 0, "title": 1, "organization": 2}


def _slots(start: datetime, end: datetime) -> list[datetime]:
    """Even-hour UTC slots from start to end, both included."""
    slot = start.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    slots = []
    while slot <= end:
        if slot >= start and slot.hour in SLOT_HOURS:
            slots.append(slot)
        slot += timedelta(hours=1)
    return slots


def _match(ticker: str, title: str, organizations: list[str]) -> str | None:
    names, symbol = TITLE_RULES[ticker]
    in_title = bool(names.search(title) or symbol.search(title))
    lowered = [name.lower() for name in NAMES[ticker]]
    in_orgs = any(
        org == name or org.startswith(f"{name} ")
        for org in organizations
        for name in lowered
    )
    if in_title and in_orgs:
        return "both"
    return "title" if in_title else "organization" if in_orgs else None


def _filter(text: str) -> dict[str, list[dict[str, Any]]]:
    """Every pool's rows of one GKG 2.1 file; rows without a page title are dropped."""
    pools: dict[str, list[dict[str, Any]]] = {key: [] for key in (*NAMES, "macro")}
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) < 27:
            continue
        found = PAGE_TITLE.search(fields[26])
        if not found:
            continue
        title = html.unescape(found.group(1)).strip()
        if not title:
            continue
        organizations = [o.strip() for o in fields[13].split(";") if o.strip()]
        try:
            tone = abs(float(fields[15].split(",")[0]))
        except ValueError:
            tone = 0.0
        row = {
            "title": title,
            "domain": fields[3],
            "url": fields[4],
            "date": fields[1],
            "tone": tone,
        }
        for ticker in NAMES:
            match = _match(ticker, title, organizations)
            if match:
                pools[ticker].append({**row, "match": match})
        if MACRO_RULE.search(title):
            pools["macro"].append({**row, "match": "title"})
    return pools


def _download(slot: datetime) -> dict[str, Any] | None:
    """One slot's pools, a missing file as missing, None when it should be retried."""
    url = BULK_URL.format(stamp=slot.strftime(STAMP_FORMAT))
    try:
        with urlopen(url, timeout=TIMEOUT_SECONDS) as response:
            data = response.read()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            text = archive.read(archive.namelist()[0]).decode("utf-8", "replace")
    except HTTPError as error:
        return {"missing": True, "pools": {}} if error.code == 404 else None
    except (OSError, HTTPException, zipfile.BadZipFile):
        return None
    return {"missing": False, "pools": _filter(text)}


def _start(cutoff: datetime) -> datetime:
    """New York midnight 7 days before the cutoff, the tool's first searchable instant."""
    return (cutoff.astimezone(NEW_YORK) - timedelta(days=LOOKBACK_DAYS)).astimezone(
        timezone.utc
    )


def _window_slots(item: dict[str, str]) -> list[datetime]:
    cutoff = parse_instant(item["cutoff"])
    return _slots(_start(cutoff), cutoff)


def fetch(request: dict[str, Any], output: Path) -> None:
    """Slots are shared by every ticker; a failed slot is left for a resumed capture."""
    folder = output.parent / "slots"
    pending = sorted(
        {
            slot
            for item in request["candidates"]
            for slot in _window_slots(item)
            if not slice_finished(folder, slot.strftime(STAMP_FORMAT))
        }
    )
    with ThreadPoolExecutor(DOWNLOADS) as pool:
        for slot, result in zip(pending, pool.map(_download, pending)):
            if result is not None:
                write_slice(folder, slot.strftime(STAMP_FORMAT), result)


def _rank(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Earliest row per URL and per title, ranked by match, tone, newest and URL."""
    urls: set[str] = set()
    titles: set[str] = set()
    unique = []
    for row in sorted(rows, key=lambda row: (row["date"], row["url"])):
        title = " ".join(row["title"].lower().split())
        if row["url"] in urls or title in titles:
            continue
        urls.add(row["url"])
        titles.add(title)
        unique.append(row)
    return sorted(
        unique,
        key=lambda row: (
            MATCH_ORDER[row["match"]],
            -row["tone"],
            -int(row["date"]),
            row["url"],
        ),
    )


def _window(
    request: dict[str, Any], raw: Path, item: dict[str, str]
) -> tuple[list[Record], dict[str, Any]]:
    cutoff = parse_instant(item["cutoff"])
    start = _start(cutoff)
    folder = raw.parent / "slots"
    rows: dict[str, list[dict[str, Any]]] = {"ticker": [], "macro": []}
    reachable = True
    missing = 0
    dropped = 0
    for slot in _window_slots(item):
        name = slot.strftime(STAMP_FORMAT)
        if not slice_finished(folder, name):
            reachable = False
            continue
        content = read_slice(folder, name)
        if content["missing"]:
            missing += 1
            reachable = False
            continue
        for pool, key in (("ticker", request["ticker"]), ("macro", "macro")):
            for row in content["pools"].get(key, []):
                try:
                    seen = datetime.strptime(row["date"], STAMP_FORMAT)
                except ValueError:
                    dropped += 1
                    continue
                if start <= seen.replace(tzinfo=timezone.utc) <= cutoff:
                    rows[pool].append(row)
    records: dict[str, Record] = {}
    truncated = False
    for pool in ("ticker", "macro"):
        ranked = _rank(rows[pool])
        truncated = truncated or len(ranked) > MAX_RECORDS
        for row in ranked[:MAX_RECORDS]:
            if row["url"] in records:
                continue
            seen = datetime.strptime(row["date"], STAMP_FORMAT).replace(
                tzinfo=timezone.utc
            )
            payload = {
                "title": row["title"],
                "domain": row["domain"],
                "url": row["url"],
                "seendate": seen.strftime(SEEN_FORMAT),
                "pool": pool,
                "window": item["date"],
            }
            records[row["url"]] = Record(
                f"{item['date']}|{row['url']}", seen, SOURCE, payload
            )
    days = Counter(
        record.public_at.astimezone(NEW_YORK).date().isoformat()
        for record in records.values()
    )
    entry = {
        "reachable": reachable,
        "records": len(records),
        "truncated": truncated,
        "missing_slots": missing,
        "earliest_reached": min(days, default=None),
        "latest_reached": max(days, default=None),
        "required_start": start.astimezone(NEW_YORK).date().isoformat(),
        "coverage_rule_met": True,
        "per_day_articles": dict(sorted(days.items())),
        "dropped_rows": dropped,
    }
    return list(records.values()), entry


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    return [
        record
        for item in request["candidates"]
        for record in _window(request, raw, item)[0]
    ]


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    """News is optional: truncated and unreachable windows still meet the rule."""
    return {
        item["date"]: {SOURCE: _window(request, raw, item)[1]}
        for item in request["candidates"]
    }


TOOL = "get_gdelt_news"
TOKEN = re.compile(r"[a-z0-9]+(?:[&.'-][a-z0-9]+)*")
STOP_WORDS = frozenset(
    "a an and are as at be by for from in is it of on or that the to was were will with".split()
)


def terms(text: str) -> set[str]:
    return set(TOKEN.findall(text.lower())) - STOP_WORDS


def serve(copy: FrozenCopy, query: str, start_date: str, end_date: str) -> str:
    """Rank the copy's articles by search-word overlap, then newest, at most 50."""
    arguments = {"query": query, "start_date": start_date, "end_date": end_date}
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
    notes = list(window.notes)
    if not copy.coverage()[SOURCE]["reachable"]:
        copy.miss(TOOL, arguments, "news_unreachable")
        notes.append("Note: part of the GDELT news before this date was not captured.")
    words = terms(query)
    if not words:
        return copy.miss(TOOL, arguments, "no_usable_terms", notes)
    bonus = int(bool(words & terms(TICKER_QUERIES.get(copy.binding.ticker, ""))))
    scored = []
    for record in copy.window(SOURCE, window):
        score = len(words & terms(record.payload["title"]))
        score += bonus if record.payload["pool"] == "ticker" else 0
        if score:
            scored.append((score, record))
    if not scored:
        return copy.miss(TOOL, arguments, "no_term_overlap", notes)
    scored.sort(key=lambda item: item[1].id)
    scored.sort(key=lambda item: (item[0], item[1].public_at), reverse=True)
    entries = [
        f"### {record.payload['title']}\n"
        f"Source: {record.payload['domain']} | Date: {record.payload['seendate']}\n"
        f"URL: {record.payload['url']}\n"
        for _, record in scored[:TOOL_MAX_RESULTS]
    ]
    heading = f"## {query} GDELT News, from {window.start} to {window.end}:"
    return "\n".join([*notes, heading, *entries])
