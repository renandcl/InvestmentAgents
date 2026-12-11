"""Optional OTLP trace export for batch and standalone entry points."""

from __future__ import annotations

import os

from strands.telemetry import StrandsTelemetry


def configure_tracing() -> None:
    """Export agent spans when an OTLP endpoint is configured, e.g. MLflow."""
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        StrandsTelemetry().setup_otlp_exporter()
