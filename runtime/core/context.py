"""Immutable, host-created identity; no ambient current run or mutable routing."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import TypedDict
from uuid import UUID, uuid4

from runtime.core.errors import (
    InvalidRunConfig,
    RunAlreadyExists,
    UnsafeRunPath,
    UnsupportedExecutionMode,
)
from runtime.decision.contracts import PolicyLimits

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_GROUPS = (
    "ANALYSTS",
    "RESEARCHERS",
    "TRADERS",
    "RISK_MANAGERS",
    "INVESTMENT_MANAGER",
)


OLLAMA_URL = "http://localhost:11434/v1"


def memory_setting(name: str, default: str) -> str:
    """`MEMORY_<name>` override of memory's local Ollama default (spec 005 PM-009)."""
    return os.environ.get(f"MEMORY_{name}") or default


MEMORY_EMBEDDING_MODEL = "qwen3-embedding:0.6b"


def memory_llm_model() -> str:
    return memory_setting("MODEL_ID", "qwen3:8b")


def memory_embedding_model() -> str:
    return memory_setting("EMBEDDING_MODEL_ID", MEMORY_EMBEDDING_MODEL)


def memory_embedding_dims() -> int | None:
    """Requested size; None keeps a custom model's native size (no `dimensions` sent)."""
    dims = os.environ.get("MEMORY_EMBEDDING_DIMS")
    if dims:
        return int(dims)
    return 1024 if memory_embedding_model() == MEMORY_EMBEDDING_MODEL else None


MODEL_MAX_RETRIES = 6
MODEL_TIMEOUT_SECONDS = 180
# Names the analysts' tool and source set; change it whenever that set changes.
SOURCE_POLICY = "008-8k-news-filings"


class MemoryMode(StrEnum):
    OFF = "OFF"
    RUN_ONLY = "RUN_ONLY"
    PERSISTENT = "PERSISTENT"


class MemoryStyle(StrEnum):
    """What agents remember: extracts of their reports or graded lessons (spec 010)."""

    EXTRACT = "EXTRACT"
    REFLECT = "REFLECT"


class Configuration(StrEnum):
    """The harness a run executes (spec 009): one agent, A1 or A2."""

    A0 = "A0"
    A1 = "A1"
    A2 = "A2"
    A3 = "A3"
    A3T = "A3T"

    @property
    def replays(self) -> bool:
        return self in (Configuration.A3, Configuration.A3T)

    @property
    def typed(self) -> bool:
        return self == Configuration.A2 or self.replays


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_run_id(value: str) -> str:
    try:
        parsed = UUID(value)
        if parsed.version != 4 or parsed.hex != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise InvalidRunConfig("Run ID must be lowercase UUID4 hex") from None
    return value


def identifier(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise InvalidRunConfig("Invalid host identifier")
    return value


def contained(root: Path, *parts: str) -> Path:
    root = Path(root)
    if not root.is_absolute():
        raise UnsafeRunPath("Root must be absolute")
    for part in parts:
        if (
            not isinstance(part, str)
            or not part
            or part in {".", ".."}
            or any(char in part for char in "/\\:\x00")
        ):
            raise UnsafeRunPath("Path components must be host-selected names")
    target = root.joinpath(*parts)
    # Detect pre-existing symlink/junction redirects, including a replaced run root.
    if root.resolve() != root or target.resolve() != target:
        raise UnsafeRunPath("Run paths cannot contain filesystem redirects")
    if not target.resolve().is_relative_to(root):
        raise UnsafeRunPath("Path escapes the run root")
    return target


@dataclass(frozen=True)
class ModelSettings:
    group: str
    base_url: str = field(repr=False)
    api_key: str = field(repr=False)
    model_id: str
    service_tier: str = ""
    seed: int = 0
    temperature: float = 0.0

    @property
    def params(self) -> dict[str, str | int | float]:
        """Chat-completion parameters that every call of the group sends."""
        params = {"seed": self.seed, "temperature": self.temperature}
        return params | (
            {"service_tier": self.service_tier} if self.service_tier else {}
        )

    @property
    def client_args(self) -> dict[str, str | int]:
        """OpenAI client arguments: retries outlast Ollama Cloud's short 500 bursts,
        and the timeout turns a stalled stream into a retryable error."""
        return {
            "base_url": self.base_url,
            "api_key": self.api_key,
            "max_retries": MODEL_MAX_RETRIES,
            "timeout": MODEL_TIMEOUT_SECONDS,
        }


class RunConfigOptions(TypedDict, total=False):
    """Optional configuration accepted by the batch analysis helper."""

    output_root: Path
    memory_mode: MemoryMode
    memory_style: MemoryStyle
    execution_mode: str
    busy_timeout: float
    cleanup_timeout: float
    memory_request_timeout: float
    models: tuple[ModelSettings, ...]
    dataset_id: str
    dataset_hash: str
    dataset_root: Path
    configuration: Configuration
    seed: int
    temperature: float
    policy_limits: PolicyLimits | None
    source_root: Path | None
    decision_model: str | None


def resolve_models(
    environ: Mapping[str, str] | None = None,
) -> tuple[ModelSettings, ...]:
    source = os.environ if environ is None else environ
    return tuple(
        ModelSettings(
            group,
            source.get(f"{group}_BASE_URL") or "http://localhost:11434/v1",
            source.get(f"{group}_API_KEY") or "ollama",
            source.get(f"{group}_MODEL_ID") or "qwen3:8b",
            source.get(f"{group}_SERVICE_TIER") or "",
        )
        for group in MODEL_GROUPS
    )


@dataclass(frozen=True)
class RunConfig:
    ticker: str
    current_date: str
    output_root: Path = REPO_ROOT / "data" / "runs"
    memory_mode: MemoryMode = MemoryMode.PERSISTENT
    memory_style: MemoryStyle = MemoryStyle.EXTRACT
    execution_mode: str = "in_process"
    busy_timeout: float = 5.0
    cleanup_timeout: float = 30.0
    memory_request_timeout: float = 600.0
    models: tuple[ModelSettings, ...] = field(
        default_factory=resolve_models, repr=False
    )
    dataset_id: str = ""
    dataset_hash: str = ""
    dataset_root: Path = REPO_ROOT / "data" / "datasets"
    configuration: Configuration = Configuration.A1
    seed: int = 0
    temperature: float = 0.0
    policy_limits: PolicyLimits | None = None
    source_root: Path | None = None
    decision_model: str | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.ticker, str)
            or not self.ticker.strip()
            or len(self.ticker) > 128
        ):
            raise InvalidRunConfig(
                "Ticker must be a nonempty string of at most 128 characters"
            )
        try:
            if date.fromisoformat(self.current_date).isoformat() != self.current_date:
                raise ValueError
        except (ValueError, TypeError):
            raise InvalidRunConfig("Date must use YYYY-MM-DD") from None
        if self.execution_mode != "in_process":
            raise UnsupportedExecutionMode(
                "Run isolation currently supports in-process execution only"
            )
        try:
            mode = MemoryMode(self.memory_mode)
            style = MemoryStyle(self.memory_style)
            configuration = Configuration(self.configuration)
        except (ValueError, TypeError):
            raise InvalidRunConfig(
                "Unsupported memory mode, memory style or configuration"
            ) from None
        if style == MemoryStyle.REFLECT and mode != MemoryMode.PERSISTENT:
            raise InvalidRunConfig("Reflection memory requires PERSISTENT memory")
        if configuration.typed != (self.policy_limits is not None):
            raise InvalidRunConfig("Only A2, A3 and A3T take policy limits")
        replay = (self.source_root is not None, self.decision_model is not None)
        if replay != (configuration.replays,) * 2:
            raise InvalidRunConfig(
                "Only A3 and A3T take a source root and a decision model"
            )
        try:
            root = Path(self.output_root).expanduser().absolute()
        except (TypeError, ValueError):
            raise InvalidRunConfig("Output root must be a local path") from None
        if str(root).startswith(("\\\\", "//")):
            raise InvalidRunConfig("A local filesystem is required")
        if root.resolve() != root:
            raise UnsafeRunPath("Output root cannot contain filesystem redirects")
        if any(
            type(value) not in (int, float)
            for value in (
                self.busy_timeout,
                self.cleanup_timeout,
                self.memory_request_timeout,
            )
        ) or not (
            0 < self.busy_timeout <= 60
            and 0 < self.cleanup_timeout <= 300
            and 0 < self.memory_request_timeout <= 86400
        ):
            raise InvalidRunConfig("Timeouts must be finite and bounded")
        if (
            not isinstance(self.models, tuple)
            or any(not isinstance(model, ModelSettings) for model in self.models)
            or {m.group for m in self.models} != set(MODEL_GROUPS)
            or len(self.models) != len(MODEL_GROUPS)
        ):
            raise InvalidRunConfig("Every model group must be configured exactly once")
        if any(
            not all(
                isinstance(v, str) and v for v in (m.base_url, m.api_key, m.model_id)
            )
            for m in self.models
        ):
            raise InvalidRunConfig("Model settings cannot be empty")
        identifier(self.dataset_id)
        if not isinstance(self.dataset_hash, str) or not re.fullmatch(
            r"[0-9a-f]{64}", self.dataset_hash
        ):
            raise InvalidRunConfig("Dataset hash must be a SHA-256 hex digest")
        dataset_root = Path(self.dataset_root).expanduser().absolute()
        if dataset_root.resolve() != dataset_root:
            raise UnsafeRunPath("Dataset root cannot contain filesystem redirects")
        object.__setattr__(self, "memory_mode", mode)
        object.__setattr__(self, "memory_style", style)
        object.__setattr__(self, "configuration", configuration)
        object.__setattr__(self, "output_root", root)
        object.__setattr__(self, "dataset_root", dataset_root)

    def model_for(self, group: str) -> ModelSettings:
        model = next(model for model in self.models if model.group == group)
        return replace(model, seed=self.seed, temperature=self.temperature)


@dataclass(frozen=True)
class RunContext:
    run_id: str
    ticker: str
    current_date: str
    created_at: str
    output_root: Path
    run_root: Path
    schema_version: int = 1

    def __post_init__(self) -> None:
        validate_run_id(self.run_id)
        if self.run_root != contained(self.output_root, self.run_id):
            raise UnsafeRunPath("Run root does not match identity")

    def path(self, *parts: str) -> Path:
        contained(self.output_root, self.run_id)
        return contained(self.run_root, *parts)

    @property
    def database_path(self) -> Path:
        return self.path("run.sqlite3")


def allocate_context(
    config: RunConfig, *, id_factory: Callable[[], UUID] = uuid4
) -> RunContext:
    # Validate the whole config before even allocating a directory.
    if not isinstance(config, RunConfig):
        raise InvalidRunConfig("RunConfig is required")
    run_id = validate_run_id(id_factory().hex)
    root = contained(config.output_root, run_id)
    config.output_root.mkdir(parents=True, exist_ok=True)
    contained(config.output_root, run_id)
    try:
        root.mkdir(exist_ok=False)
    except FileExistsError:
        raise RunAlreadyExists("Run allocation collision") from None
    return RunContext(
        run_id, config.ticker, config.current_date, utc_now(), config.output_root, root
    )
