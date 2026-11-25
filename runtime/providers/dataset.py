"""Frozen study dataset binding and the read-only copy providers serve (spec 006)."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agents.hooks.contracts import ContractError
from runtime.core.context import contained
from runtime.providers.cache import provider_context
from runtime.providers.capture import record_from_dict
from runtime.providers.timecut import (
    ClampResult,
    Record,
    admit,
    format_instant,
    parse_instant,
    start_of,
)
from runtime.store.artifacts import hash_file

if TYPE_CHECKING:
    from runtime.core.context import RunConfig

PURGED_MARKER = "purged.json"
MISSES_FILE = "misses.jsonl"


class DatasetMismatch(ContractError):
    pass


def load_manifest(dataset_dir: Path, dataset_hash: str) -> dict[str, Any]:
    """Return the manifest after refusing a purged or changed dataset."""
    if (dataset_dir / PURGED_MARKER).exists():
        raise DatasetMismatch("Dataset was purged")
    path = dataset_dir / "manifest.json"
    if hash_file(path) != dataset_hash:
        raise DatasetMismatch("Dataset manifest hash does not match")
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class DatasetBinding:
    dataset_id: str
    dataset_hash: str
    dataset_dir: Path
    copy_key: str
    ticker: str
    cutoff: datetime

    def environment(self) -> dict[str, str]:
        return {
            "INVESTMENT_DATASET_DIR": str(self.dataset_dir),
            "INVESTMENT_DATASET_HASH": self.dataset_hash,
            "INVESTMENT_COPY_KEY": self.copy_key,
            "INVESTMENT_TICKER": self.ticker,
            "INVESTMENT_CUTOFF": format_instant(self.cutoff),
        }

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> DatasetBinding:
        directory = Path(environ["INVESTMENT_DATASET_DIR"])
        return cls(
            directory.name,
            environ["INVESTMENT_DATASET_HASH"],
            directory,
            environ["INVESTMENT_COPY_KEY"],
            environ["INVESTMENT_TICKER"],
            parse_instant(environ["INVESTMENT_CUTOFF"]),
        )


def resolve_copy(config: RunConfig) -> DatasetBinding:
    """Bind a run to its (ticker, date) copy before any storage exists."""
    directory = contained(config.dataset_root, config.dataset_id)
    manifest = load_manifest(directory, config.dataset_hash)
    ticker = config.ticker.upper()
    entry = manifest["copies"].get(f"{ticker}|{config.current_date}")
    if entry is None:
        raise DatasetMismatch("The dataset has no copy for this ticker and date")
    cutoff = next(
        item["cutoff"]
        for item in manifest["dates"]
        if item["date"] == config.current_date
    )
    return DatasetBinding(
        config.dataset_id,
        config.dataset_hash,
        directory,
        entry["key"],
        ticker,
        parse_instant(cutoff),
    )


@dataclass(frozen=True)
class FrozenCopy:
    binding: DatasetBinding
    folder: Path
    misses: Path
    files: frozenset[str] = frozenset()

    @classmethod
    def open(cls, binding: DatasetBinding, cache_root: Path) -> FrozenCopy:
        """Verify the manifest and every file of this copy before serving it."""
        manifest = load_manifest(binding.dataset_dir, binding.dataset_hash)
        entry = next(
            (e for e in manifest["copies"].values() if e["key"] == binding.copy_key),
            None,
        )
        if entry is None:
            raise DatasetMismatch("The dataset has no copy for this key")
        folder = contained(binding.dataset_dir, "copies", binding.copy_key)
        if any(
            hash_file(folder / name) != digest
            for name, digest in entry["files"].items()
        ):
            raise DatasetMismatch("A dataset copy file changed")
        return cls(binding, folder, cache_root / MISSES_FILE, frozenset(entry["files"]))

    @classmethod
    def for_provider(cls, provider_id: str) -> FrozenCopy:
        """Open the run's copy inside its owned MCP provider process."""
        root = provider_context(provider_id).root
        return cls.open(DatasetBinding.from_environment(os.environ), root)

    def owns(self, symbol: str) -> bool:
        return symbol.strip().upper().lstrip("$") == self.binding.ticker

    def has(self, source: str) -> bool:
        """Whether this copy's manifest lists the source; older builds may not."""
        return f"{source}.json" in self.files

    def coverage(self) -> dict[str, Any]:
        return json.loads((self.folder / "coverage.json").read_text("utf-8"))

    def records(self, source: str) -> list[Record]:
        data = json.loads((self.folder / f"{source}.json").read_text("utf-8"))
        return [record_from_dict(item) for item in data["records"]]

    def window(self, source: str, window: ClampResult) -> list[Record]:
        """Records public on the window's dates, newest first; only the cutoff is inclusive."""
        start = start_of(window.start)
        return sorted(
            (
                record
                for record in self.records(source)
                if start <= record.public_at
                and admit(record.public_at, window.window_end)
                and (
                    window.window_end == self.binding.cutoff
                    or record.public_at < window.window_end
                )
            ),
            key=lambda record: (record.public_at, record.id),
            reverse=True,
        )

    def miss(
        self,
        tool: str,
        arguments: Mapping[str, Any],
        reason: str,
        notes: Sequence[str] = (),
    ) -> str:
        """Log a request the copy cannot answer; keep any clamp notes in the reply."""
        line = {
            "tool": tool,
            "arguments": dict(arguments),
            "reason": reason,
            "recorded_at": format_instant(datetime.now(timezone.utc)),
        }
        with self.misses.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(line, sort_keys=True) + "\n")
        return "\n".join([*notes, f"No data available ({reason})."])
