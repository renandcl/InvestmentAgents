# ruff: noqa: E402
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from runtime.providers.capture import run_cli
from runtime.providers.timecut import Record
from services import edgar_service, filings_service


def fetch(request: dict[str, Any], output: Path) -> None:
    edgar_service.fetch(request, output)
    filings_service.fetch(request, output)


def normalize(request: dict[str, Any], raw: Path) -> list[Record]:
    return edgar_service.normalize(request, raw) + filings_service.normalize(
        request, raw
    )


def coverage(request: dict[str, Any], raw: Path) -> dict[str, dict[str, Any]]:
    entries = edgar_service.coverage(request, raw)
    for day, sources in filings_service.coverage(request, raw).items():
        entries[day].update(sources)
    return entries


if __name__ == "__main__":
    raise SystemExit(run_cli(fetch, normalize, coverage=coverage))
