import importlib.util
import io
import json
import os
import sys
import unittest
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import pandas as pd

from runtime.core.errors import InvalidRunConfig
from runtime.providers.capture import write_slice
from runtime.providers.timecut import format_instant
from runtime.store.artifacts import hash_file
from utils.extract_dataset import (
    STATEMENTS,
    build,
    capture,
    child_environment,
    copy_key,
    last_closed_friday,
    run_provider,
)

FAKE_PROVIDER = """
import json
import sys
from datetime import date
from pathlib import Path

from runtime.providers.capture import read_slice, run_cli, slice_finished, write_slice
from runtime.providers.timecut import Record, public_at_from_date

HERE = Path(__file__).parent


def fetch(request, output):
    if slice_finished(output, "history"):
        return
    with (HERE / "calls.log").open("a", encoding="utf-8") as log:
        log.write(request["ticker"] + "\\n")
    bars = json.loads((HERE / "bars.json").read_text(encoding="utf-8"))
    write_slice(output, "history", bars[request["ticker"]])


def normalize(request, raw):
    return [
        Record(day, public_at_from_date(date.fromisoformat(day)), "prices", {"Close": 10.0})
        for day in read_slice(raw, "history")
    ]


raise SystemExit(run_cli(fetch, normalize))
"""


FAKE_SOURCES = """
import json
import sys
from pathlib import Path

from runtime.providers.capture import run_cli

SOURCES = sys.argv.pop(1).split(",")
GAPS = Path(__file__).parent / "gaps.json"


def coverage(request, raw):
    gaps = json.loads(GAPS.read_text(encoding="utf-8")) if GAPS.exists() else []
    return {
        item["date"]: {source: {"coverage_rule_met": True} for source in SOURCES}
        for item in request["candidates"]
        if item["date"] not in gaps
    }


raise SystemExit(run_cli(lambda request, output: None, lambda request, raw: [], coverage=coverage))
"""


def load_service(name: str, path: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    return service


def candidate(day: str, cutoff: str) -> dict[str, str]:
    return {"date": day, "cutoff": cutoff, "execution": day, "exit": day}


def weekdays(start: date, end: date) -> list[str]:
    days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    return [day.isoformat() for day in days if day.weekday() < 5]


class ExtractDatasetTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.script = self.root / "fake_provider.py"
        self.script.write_text(FAKE_PROVIDER, encoding="utf-8")
        sources = self.root / "fake_sources.py"
        sources.write_text(FAKE_SOURCES, encoding="utf-8")
        self.commands = {
            "yfinance": [sys.executable, "-B", str(self.script)],
            "edgar": [
                sys.executable,
                "-B",
                str(sources),
                "edgar_balance,edgar_cashflow,edgar_income,form4_transactions,form8k_events",
            ],
            "gdelt": [sys.executable, "-B", str(sources), "gdelt_news"],
            "reddit": [sys.executable, "-B", str(sources), "reddit_posts"],
        }
        self.days = weekdays(date(2025, 12, 1), date(2026, 1, 30))

    def run_capture(self, bars: dict[str, list[str]]) -> None:
        (self.root / "bars.json").write_text(json.dumps(bars), encoding="utf-8")
        capture(
            "cap",
            date(2025, 12, 8),
            date(2026, 1, 30),
            date(2025, 4, 1),
            tickers=tuple(bars),
            captures_root=self.root / "captures",
            provider_commands=self.commands,
        )

    def run_build(self, dataset_id: str = "study") -> str:
        return build(
            "cap",
            dataset_id,
            captures_root=self.root / "captures",
            datasets_root=self.root / "datasets",
            scoring_root=self.root / "scoring",
            provider_commands=self.commands,
        )

    def calls(self) -> list[str]:
        return (self.root / "calls.log").read_text(encoding="utf-8").splitlines()

    def manifest(self, dataset_id: str = "study") -> dict:
        path = self.root / "datasets" / dataset_id / "manifest.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_capture_resumes_and_rebuild_makes_no_vendor_call(self) -> None:
        bars = {"AAPL": self.days, "MSFT": self.days}
        self.run_capture(bars)
        self.run_capture(bars)
        self.assertEqual(sorted(self.calls()), ["AAPL", "MSFT"])
        self.run_build("first")
        self.run_build("second")
        self.assertEqual(len(self.calls()), 2)

    def test_copy_holds_only_admitted_records(self) -> None:
        self.run_capture({"AAPL": self.days})
        digest = self.run_build()
        manifest_path = self.root / "datasets" / "study" / "manifest.json"
        self.assertEqual(digest, hash_file(manifest_path))
        day = self.manifest()["dates"][0]
        copy = self.root / "datasets/study/copies" / copy_key("AAPL", day["date"])
        prices = json.loads((copy / "prices.json").read_text(encoding="utf-8"))
        self.assertEqual(prices["records"][-1]["id"], "2025-12-11")
        coverage = json.loads((copy / "coverage.json").read_text(encoding="utf-8"))
        removed = {"insider_transactions", "insider_sentiment", "finnhub_news"}
        self.assertFalse(removed & set(coverage))
        self.assertEqual(day["date"], "2025-12-12")
        self.assertEqual(day["exit"], "2025-12-19")

    def test_scoring_stays_outside_dataset_and_is_hashed(self) -> None:
        self.run_capture({"AAPL": self.days})
        self.run_build()
        scoring = self.root / "scoring" / "study" / "scoring.json"
        self.assertEqual(
            self.manifest()["scoring"], {"scoring.json": hash_file(scoring)}
        )
        dataset_files = (self.root / "datasets" / "study").rglob("*")
        self.assertFalse(any(path.name == "scoring.json" for path in dataset_files))

    def test_build_refuses_existing_dataset_and_purged_capture(self) -> None:
        self.run_capture({"AAPL": self.days})
        self.run_build()
        with self.assertRaises(FileExistsError):
            self.run_build()
        (self.root / "captures" / "cap" / "purged.json").write_text(
            "{}", encoding="utf-8"
        )
        with self.assertRaises(ValueError):
            self.run_build("other")

    def test_one_tickers_gap_limits_the_shared_calendar(self) -> None:
        gap = [day for day in self.days if day != "2026-01-09"]
        self.run_capture({"AAPL": self.days, "MSFT": gap})
        self.run_build()
        manifest = self.manifest()
        dates = [item["date"] for item in manifest["dates"]]
        self.assertEqual(dates, ["2025-12-12", "2025-12-19", "2025-12-26"])
        excluded = manifest["coverage_summary"]["excluded_dates"]
        self.assertIn("2026-01-02", excluded)
        self.assertIn("2026-01-09", excluded)
        self.assertEqual({key.split("|")[1] for key in manifest["copies"]}, set(dates))

    def test_resumed_capture_refuses_different_arguments(self) -> None:
        self.run_capture({"AAPL": self.days})
        with self.assertRaises(ValueError):
            capture(
                "cap",
                date(2026, 1, 1),
                date(2026, 1, 30),
                date(2025, 4, 1),
                tickers=("AAPL",),
                captures_root=self.root / "captures",
                provider_commands=self.commands,
            )

    def test_identifiers_cannot_leave_their_storage_root(self) -> None:
        with self.assertRaises(InvalidRunConfig):
            capture(
                "../escape",
                date(2026, 1, 1),
                date(2026, 1, 30),
                date(2025, 4, 1),
                captures_root=self.root / "captures",
            )
        with self.assertRaises(InvalidRunConfig):
            build("cap", "../escape", captures_root=self.root / "captures")

    def test_friday_that_has_not_closed_is_not_scheduled(self) -> None:
        thursday = datetime(2026, 1, 8, 22, tzinfo=timezone.utc)
        before_close = datetime(2026, 1, 9, 20, tzinfo=timezone.utc)
        after_close = datetime(2026, 1, 9, 22, tzinfo=timezone.utc)
        self.assertEqual(last_closed_friday(thursday), date(2026, 1, 2))
        self.assertEqual(last_closed_friday(before_close), date(2026, 1, 2))
        self.assertEqual(last_closed_friday(after_close), date(2026, 1, 9))

    def test_only_fetch_loads_provider_env_file(self) -> None:
        with patch("utils.extract_dataset.subprocess.run") as run:
            for action in ("fetch", "normalize"):
                run_provider(STATEMENTS, action, {}, self.root, None)
        fetch, normalize = (call.args[0] for call in run.call_args_list)
        self.assertIn("--env-file", fetch)
        self.assertNotIn("--env-file", normalize)

    def test_only_fetch_receives_vendor_keys(self) -> None:
        keys = {
            "SEC_USER_AGENT": "fixture",
            "REDDIT_CLIENT_ID": "fixture",
        }
        with patch.dict(os.environ, keys):
            self.assertIn("SEC_USER_AGENT", child_environment("fetch"))
            offline = child_environment("normalize")
        self.assertNotIn("SEC_USER_AGENT", offline)
        self.assertNotIn("REDDIT_CLIENT_ID", offline)

    def test_provider_gap_excludes_date_from_shared_calendar(self) -> None:
        (self.root / "gaps.json").write_text('["2026-01-09"]', encoding="utf-8")
        self.run_capture({"AAPL": self.days})
        self.run_build()
        manifest = self.manifest()
        self.assertNotIn("2026-01-09", [item["date"] for item in manifest["dates"]])
        self.assertIn("2026-01-09", manifest["coverage_summary"]["excluded_dates"])

    def test_empty_price_history_is_not_marked_finished(self) -> None:
        service = load_service(
            "yfin_capture_service",
            "mcp-servers/yfin-market-data-server/services/yfin_service.py",
        )
        output = self.root / "raw"
        with patch.object(service.yf, "Ticker") as ticker:
            ticker.return_value.history.return_value = pd.DataFrame()
            with self.assertRaises(ValueError):
                service.fetch({"ticker": "AAPL"}, output)
        self.assertFalse((output / "history.done").exists())


FORM4 = """<ownershipDocument>
<issuer><issuerCik>0000320193</issuerCik></issuer>
<reportingOwner>
<reportingOwnerId><rptOwnerName>KONDO CHRIS</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><officerTitle>Principal Accounting Officer</officerTitle>
</reportingOwnerRelationship>
</reportingOwner>
<nonDerivativeTable>
<nonDerivativeTransaction>
<securityTitle><value>Common Stock</value></securityTitle>
<transactionDate><value>2026-01-06</value></transactionDate>
<transactionCoding><transactionCode>M</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>7371</value></transactionShares>
<transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
</transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>22469</value>
</sharesOwnedFollowingTransaction></postTransactionAmounts>
</nonDerivativeTransaction>
<nonDerivativeTransaction>
<securityTitle><value>Common Stock</value></securityTitle>
<transactionDate><value>2026-01-06</value></transactionDate>
<transactionCoding><transactionCode>F</transactionCode><footnoteId id="F2"/>
</transactionCoding>
<transactionAmounts><transactionShares><value>3619</value></transactionShares>
<transactionPricePerShare><value>249.34</value></transactionPricePerShare>
<transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
</transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>18850</value>
</sharesOwnedFollowingTransaction></postTransactionAmounts>
</nonDerivativeTransaction>
</nonDerivativeTable>
<derivativeTable>
<derivativeTransaction>
<securityTitle><value>Restricted Stock Unit</value><footnoteId id="F1"/></securityTitle>
<transactionDate><value>2026-01-06</value></transactionDate>
<transactionCoding><transactionCode>M</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>1914</value></transactionShares>
<transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
</transactionAmounts>
</derivativeTransaction>
</derivativeTable>
<footnotes>
<footnote id="F1">Each restricted stock unit is one share of common stock.</footnote>
<footnote id="F2">Shares withheld for taxes. No shares were sold.</footnote>
</footnotes>
</ownershipDocument>"""
FILING = {
    "accessionNumber": "0001631982-26-000009",
    "form": "4",
    "acceptanceDateTime": "2026-01-08T22:30:16.000Z",
    "primaryDocument": "xslF345X05/form4.xml",
    "items": "",
}
OLD_FILING = {
    **FILING,
    "accessionNumber": "old",
    "acceptanceDateTime": "2025-11-01T22:30:16.000Z",
}


def edgar_service(name: str) -> Any:
    """Load the EDGAR services package, whose modules share `sec.py`."""
    directory = Path("mcp-servers/edgar-fundamentals-data-server/services")
    spec = importlib.util.spec_from_file_location(
        "edgar_capture_services",
        directory / "__init__.py",
        submodule_search_locations=[str(directory)],
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = package
    spec.loader.exec_module(package)
    return sys.modules[f"{spec.name}.{name}"]


def submissions(*filings: dict[str, str]) -> dict[str, Any]:
    recent = {key: [filing[key] for filing in filings] for key in FILING}
    return {"filings": {"recent": recent}}


def fact(accn: str, filed: str, end: str, val: int, start: str = "") -> dict:
    form, fp = ("10-K", "FY") if accn == "k" else ("10-Q", "Q2")
    row = {"accn": accn, "form": form, "fp": fp, "filed": filed, "end": end}
    return {**row, "val": val, **({"start": start} if start else {})}


class FundamentalsCaptureTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.raw = Path(folder.name)

    def test_edgar_statements_use_each_filings_own_period(self) -> None:
        service = edgar_service("edgar_service")
        units = {
            "NetIncomeLoss": [
                fact("q2", "2026-04-30", "2026-03-28", 10, "2025-12-28"),
                fact("q2", "2026-04-30", "2026-03-28", 25, "2025-09-28"),
                fact("k", "2025-10-31", "2025-09-27", 40, "2024-09-29"),
                fact("k", "2025-10-31", "2025-09-27", 12, "2025-06-29"),
            ],
            "NetCashProvidedByUsedInOperatingActivities": [
                fact("q2", "2026-04-30", "2026-03-28", 60, "2025-09-28"),
                fact("q2", "2026-04-30", "2026-03-28", 110, "2025-03-30"),
            ],
            "Assets": [
                fact("q2", "2026-04-30", "2026-03-28", 300),
                fact("q2", "2026-04-30", "2026-03-28", 200, "2025-09-28"),
                fact("q2", "2026-04-30", "2025-09-27", 200),
            ],
        }
        gaap = {name: {"units": {"USD": rows}} for name, rows in units.items()}
        write_slice(self.raw, "companyfacts", {"facts": {"us-gaap": gaap}})
        records = {(r.source, r.id): r for r in service.normalize({}, self.raw)}
        key = "quarterly|2026-03-28|2026-04-30"
        quarter = records["edgar_income", key]
        self.assertEqual(quarter.payload["NetIncomeLoss"], 10)
        self.assertEqual(format_instant(quarter.public_at), "2026-05-01T03:59:59Z")
        cash = records["edgar_cashflow", key].payload
        self.assertEqual(cash["Period Start"], "2025-09-28")
        self.assertEqual(cash["NetIncomeLoss"], 25)
        self.assertEqual(cash["NetCashProvidedByUsedInOperatingActivities"], 60)
        annual = records["edgar_income", "annual|2025-09-27|2025-10-31"]
        self.assertEqual(annual.payload["NetIncomeLoss"], 40)
        self.assertEqual(records["edgar_balance", key].payload["Assets"], 300)

        fresh = candidate("2026-08-28", "2026-08-28T04:00:00Z")
        stale = candidate("2026-09-04", "2026-09-04T04:00:00Z")
        entries = service.coverage({"candidates": [fresh, stale]}, self.raw)
        self.assertTrue(entries["2026-08-28"]["edgar_income"]["coverage_rule_met"])
        self.assertFalse(entries["2026-09-04"]["edgar_income"]["coverage_rule_met"])

    def test_form4_lines_keep_their_footnotes_and_need_the_index(self) -> None:
        service = edgar_service("filings_service")
        write_slice(self.raw, "cik", {"cik": 320193})
        write_slice(self.raw, "submissions", submissions(FILING))
        write_slice(self.raw, f"form4-{FILING['accessionNumber']}", {"xml": FORM4})
        records = service.normalize({}, self.raw)
        self.assertEqual(
            [(r.payload["Code"], r.payload["Derivative"]) for r in records],
            [("M", False), ("F", False), ("M", True)],
        )
        self.assertEqual(
            records[1].payload["Footnotes"],
            ["Shares withheld for taxes. No shares were sold."],
        )
        self.assertEqual(format_instant(records[0].public_at), "2026-01-08T22:30:16Z")
        request = {"candidates": [candidate("2026-01-09", "2026-01-09T05:00:00Z")]}
        entry = service.coverage(request, self.raw)["2026-01-09"]["form4_transactions"]
        self.assertEqual((entry["records"], entry["required_start"]), (3, "2025-12-10"))
        missing = service.coverage(request, self.raw / "missing")["2026-01-09"]
        self.assertFalse(missing["form4_transactions"]["coverage_rule_met"])

    def test_form4_keeps_only_the_issuer_older_pages_and_fails_on_gaps(self) -> None:
        service = edgar_service("filings_service")
        other = {**FILING, "accessionNumber": "other-issuer"}
        paged = {**FILING, "accessionNumber": "paged"}
        index = submissions(FILING, other)
        page = "CIK0000320193-submissions-001.json"
        index["filings"]["files"] = [
            {"name": page, "filingFrom": "2025-01-01", "filingTo": "2025-12-31"}
        ]
        write_slice(self.raw, "cik", {"cik": 320193})
        write_slice(self.raw, "submissions", index)
        request = {"candidates": [candidate("2026-01-09", "2026-01-09T05:00:00Z")]}
        self.assertEqual(service.sec.pages(self.raw, request["candidates"]), [page])
        self.assertEqual(service.sec.pages(self.raw, []), [])
        later = candidate("2026-02-13", "2026-02-13T05:00:00Z")
        both = {"candidates": [*request["candidates"], later]}
        entries = service.sec.coverage(both, self.raw, "form4_transactions", [])
        self.assertEqual(
            [entries[d]["form4_transactions"]["reachable"] for d in sorted(entries)],
            [False, True],
        )
        write_slice(self.raw, page, submissions(paged)["filings"]["recent"])
        self.assertTrue(service.sec.indexed(self.raw, request["candidates"]))
        foreign = FORM4.replace("0000320193", "0001874178")
        write_slice(self.raw, f"form4-{FILING['accessionNumber']}", {"xml": FORM4})
        write_slice(self.raw, "form4-other-issuer", {"xml": foreign})
        with self.assertRaisesRegex(ValueError, "form4-paged was not captured"):
            service.normalize(request, self.raw)
        write_slice(self.raw, "form4-paged", {"xml": FORM4})
        accessions = {
            r.payload["Accession"] for r in service.normalize(request, self.raw)
        }
        self.assertEqual(accessions, {FILING["accessionNumber"], "paged"})

    def test_filing_requests_send_the_contact_and_pause(self) -> None:
        service = edgar_service("filings_service")
        write_slice(self.raw, "cik", {"cik": 320193})
        response = Mock(text=FORM4)
        response.json.return_value = submissions(FILING, OLD_FILING)
        request = {
            "ticker": "AAPL",
            "candidates": [candidate("2026-01-09", "2026-01-09T05:00:00Z")],
        }
        with (
            patch.dict(os.environ, {"SEC_USER_AGENT": "Study contact"}),
            patch.object(service.sec.requests, "get", return_value=response) as get,
            patch.object(service.sec.time, "sleep") as sleep,
        ):
            service.fetch(request, self.raw)
            service.fetch(request, self.raw)
        self.assertEqual(get.call_count, 2)
        for call in get.call_args_list:
            self.assertEqual(call.kwargs["headers"], {"User-Agent": "Study contact"})
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [0.12, 0.12])

    def test_8k_exhibits_are_found_by_index_type(self) -> None:
        events = edgar_service("events_service")
        filing = {
            **FILING,
            "form": "8-K",
            "primaryDocument": "nvda-8k.htm",
            "items": "2.02,9.01",
        }
        write_slice(self.raw, "cik", {"cik": 1045810})
        write_slice(self.raw, "submissions", submissions(filing))
        pages = {
            "index.htm": '<td><a href="/a/q3fy26pr.htm">q3fy26pr.htm</a></td>'
            "<td>EX-99.1</td>"
            '<td><a href="/a/letter.txt">letter.txt</a></td><td>EX-99.2</td>'
            '<td><a href="/a/logo.jpg">logo.jpg</a></td><td>GRAPHIC</td>',
            "nvda-8k.htm": "<ix:header>hidden facts</ix:header><p>FORM 8-K</p>"
            "<p>Item 2.02</p>",
            "q3fy26pr.htm": "<p>Record revenue</p>",
            "letter.txt": "CFO letter: revenue growth < 5%\nmargin > 10%",
        }

        def respond(url: str, **kwargs: Any) -> Mock:
            return Mock(text=next(v for k, v in pages.items() if url.endswith(k)))

        request = {
            "ticker": "NVDA",
            "candidates": [candidate("2026-01-09", "2026-01-09T05:00:00Z")],
        }
        with (
            patch.dict(os.environ, {"SEC_USER_AGENT": "Study contact"}),
            patch.object(events.sec.requests, "get", side_effect=respond),
            patch.object(events.sec.time, "sleep"),
        ):
            events.fetch(request, self.raw)
        [record] = events.normalize(request, self.raw)
        self.assertEqual(
            record.payload["Items"],
            [
                "2.02 Results of Operations and Financial Condition",
                "9.01 Financial Statements and Exhibits",
            ],
        )
        self.assertIn("Record revenue", record.payload["Text"])
        self.assertIn("revenue growth < 5% margin > 10%", record.payload["Text"])
        gap = self.raw / "gap"
        write_slice(gap, "submissions", submissions(filing))
        with self.assertRaisesRegex(ValueError, "was not captured"):
            events.normalize(request, gap)


GDELT_PATH = "mcp-servers/gdelt-news-data-server/services/gdelt_news_service.py"


class NewsCaptureTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.raw = Path(folder.name) / "ticker"
        self.request = {
            "ticker": "AAPL",
            "candidates": [candidate("2026-01-09", "2026-01-09T05:00:00Z")],
        }

    def test_gdelt_bulk_slots_pool_cut_rank_and_report_gaps(self) -> None:
        service = load_service("gdelt_bulk_capture", GDELT_PATH)

        def row(
            stamp: str, url: str, title: str, orgs: str = "", tone: str = "1"
        ) -> str:
            fields = [""] * 27
            fields[1], fields[3], fields[4] = stamp, "example.com", url
            fields[13], fields[15] = orgs, f"{tone},0"
            fields[26] = f"<PAGE_TITLE>{title}</PAGE_TITLE>"
            return "\t".join(fields)

        def archive(lines: list[str]) -> io.BytesIO:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as handle:
                handle.writestr("slot.gkg.csv", "\n".join(lines))
            return io.BytesIO(buffer.getvalue())

        last = "20260109040000"
        slots = {
            last: [
                row(last, "u1", "Apple earnings beat", "apple inc"),
                row(last, "u2", "Apple earnings beat"),
                row(last, "u3", "iPhone maker cuts jobs", "apple inc", tone="9"),
                row("20260109050100", "u4", "Apple after the cutoff"),
                row(last, "u5", "Oranges are cheap"),
            ],
            "20260108040000": [
                row("20260108040000", f"m{n}", f"Tariffs story {n}") for n in range(251)
            ],
        }
        requested = []

        def opened(url: str, timeout: int) -> io.BytesIO:
            stamp = url.rsplit("/", 1)[1][:14]
            requested.append(stamp)
            if stamp == "20260105040000":
                raise HTTPError(url, 404, "Not Found", {}, None)
            return archive(slots.get(stamp, []))

        with patch.object(service, "urlopen", side_effect=opened):
            service.fetch(self.request, self.raw)
        self.assertEqual(len(requested), 7 * 12)
        self.assertTrue(
            all(s[8:10] in {f"{h:02d}" for h in range(0, 24, 2)} for s in requested)
        )
        records = service.normalize(self.request, self.raw)
        ticker = [r.payload["url"] for r in records if r.payload["pool"] == "ticker"]
        self.assertEqual(ticker, ["u1", "u3"])
        self.assertEqual(sum(r.payload["pool"] == "macro" for r in records), 250)
        entry = service.coverage(self.request, self.raw)["2026-01-09"]["gdelt_news"]
        self.assertTrue(entry["truncated"])
        self.assertEqual(entry["missing_slots"], 1)
        self.assertFalse(entry["reachable"])
        self.assertTrue(entry["coverage_rule_met"])


REDDIT_PATH = "mcp-servers/reddit-news-data-server/services/reddit_news_service.py"


class RedditCaptureTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.raw = Path(folder.name)
        self.service = load_service("reddit_capture", REDDIT_PATH)
        self.request = {
            "ticker": "AAPL",
            "candidates": [candidate("2026-01-09", "2026-01-09T05:00:00Z")],
        }

    def write_searches(self, reached: set[str]) -> Path:
        raw = self.raw / "-".join(sorted(reached))
        recent = datetime(2026, 1, 8, tzinfo=timezone.utc).timestamp()
        old = datetime(2025, 12, 1, tzinfo=timezone.utc).timestamp()
        for name in self.service.SENTIMENT_SUBREDDITS:
            for variant in ("symbol", "cashtag", "name"):
                posts = [
                    {"id": f"{name}{variant}{n}", "created_utc": recent}
                    for n in range(200)
                ]
                if name in reached:
                    posts.append({"id": f"{name}{variant}old", "created_utc": old})
                write_slice(raw, f"{name}-{variant}", posts)
        return raw

    def test_posts_hold_no_engagement_and_200_posts_are_capped(self) -> None:
        recent = datetime(2026, 1, 8, tzinfo=timezone.utc).timestamp()
        self.assertTrue(self.service.search_reached([{}] * 199, recent))
        self.assertFalse(self.service.search_reached([{}] * 200, recent))
        raw = self.write_searches(set())
        record = self.service.normalize(self.request, raw)[0]
        self.assertNotIn("score", record.payload)
        self.assertNotIn("num_comments", record.payload)

    def test_three_of_five_active_subreddits_must_reach_lookback(self) -> None:
        def met(reached: set[str]) -> bool:
            raw = self.write_searches(reached)
            entries = self.service.coverage(self.request, raw)
            return entries["2026-01-09"]["reddit_posts"]["coverage_rule_met"]

        stocks = self.service.coverage(self.request, self.write_searches({"stocks"}))
        entry = stocks["2026-01-09"]["reddit_posts"]["subreddits"]["stocks"]
        self.assertEqual((entry["reached"], entry["capped"]), (True, True))
        self.assertFalse(met({"stocks", "investing", "finance"}))
        self.assertTrue(met({"stocks", "investing", "options"}))


if __name__ == "__main__":
    unittest.main()
