"""Derived, atomically published exports; SQLite remains the authority."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any

from agents.hooks.specs import AGENT_SPECS
from runtime.core.context import REPO_ROOT
from runtime.core.types import ArtifactRecord
from runtime.store.report import render_report

if TYPE_CHECKING:
    from runtime.core.context import RunContext
    from runtime.core.types import ArtifactContext, StateSnapshot
    from runtime.store import RunStore


def hash_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def provenance() -> dict[str, Any]:
    def git(*args: str) -> str | None:
        try:
            result = subprocess.run(
                ["git", *args],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            return result.stdout.strip() if result.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            return None

    revision, status = git("rev-parse", "HEAD"), git("status", "--porcelain")
    return {
        "code_revision": revision,
        "dirty": bool(status) if status is not None else None,
        "lockfile_hash": hash_file(REPO_ROOT / "uv.lock"),
        "prompt_hashes": {
            agent: hash_file(REPO_ROOT / spec.prompt_path)
            for agent, spec in AGENT_SPECS.items()
        },
    }


def atomic_write(context: ArtifactContext, name: str, data: bytes) -> Path:
    path = context.path(name)
    temporary = None
    try:
        with NamedTemporaryFile(mode="wb", dir=context.path(), delete=False) as stream:
            temporary = stream.name
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # Revalidate redirects just before publishing; host runs are trusted.
        deadline = time.monotonic() + 1.0
        while True:
            try:
                os.replace(temporary, context.path(name))
                break
            except PermissionError:
                # Windows readers can briefly deny delete sharing. Keep the old
                # complete file visible and retry only within a finite deadline.
                if os.name != "nt" or time.monotonic() >= deadline:
                    raise
                time.sleep(0.005)
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
    return path


def collect_misses(context: RunContext) -> dict[str, Any]:
    """Merge each provider's miss log into one run-level record."""
    misses = []
    cache = context.path("cache")
    for log in sorted(cache.glob("*/misses.jsonl")) if cache.is_dir() else ():
        for line in log.read_text(encoding="utf-8").splitlines():
            misses.append({"provider": log.parent.name, **json.loads(line)})
    return {"version": 1, "misses": misses}


def export_final(context: RunContext, snapshot: StateSnapshot) -> list[ArtifactRecord]:
    # Files precede the database commit and must never predict its outcome.
    values = dict(snapshot.values)
    values.pop("status", None)
    values["lifecycle_status_source"] = "run.sqlite3"
    values["snapshot_sequence"] = snapshot.sequence
    documents = (
        (
            "state",
            "shared_document.json",
            json.dumps(values, ensure_ascii=False, indent=2) + "\n",
        ),
        ("report", "report.md", render_report(values)),
        ("misses", "misses.json", json.dumps(collect_misses(context), indent=2) + "\n"),
    )
    artifacts = []
    for kind, name, text in documents:
        data = text.encode("utf-8")
        atomic_write(context, name, data)
        artifacts.append(
            ArtifactRecord(
                name,
                kind,
                hashlib.sha256(data).hexdigest(),
                len(data),
                snapshot.sequence,
            )
        )
    return artifacts


def refresh_manifest(store: RunStore) -> dict[str, Any]:
    record = store.inspect()
    atomic_write(
        store.context,
        "manifest.json",
        (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )
    return record
