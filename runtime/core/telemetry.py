"""Optional OTLP trace export for batch and standalone entry points."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from strands.telemetry import StrandsTelemetry


def configure_tracing() -> None:
    """Export agent spans when an OTLP endpoint is configured, e.g. MLflow."""
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        StrandsTelemetry().setup_otlp_exporter()


@contextmanager
def step(run_id: str, name: str, inputs: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Trace one step of a run; what the caller puts in the yielded dict is its output."""
    outputs: dict[str, Any] = {}
    with trace.get_tracer("investment-agents").start_as_current_span(name) as span:
        span.set_attribute("run.id", run_id)
        span.set_attribute("mlflow.spanInputs", json.dumps(inputs))
        yield outputs
        span.set_attribute("mlflow.spanOutputs", json.dumps(outputs))
