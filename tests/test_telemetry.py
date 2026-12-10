"""Offline acceptance for optional OTLP trace export."""

import os
import unittest
from unittest.mock import patch

from runtime.core import telemetry


class TelemetryTests(unittest.TestCase):
    def test_spans_are_exported_only_when_an_endpoint_is_set(self) -> None:
        with patch.object(telemetry, "StrandsTelemetry") as strands:
            with patch.dict(os.environ, {"OTEL_EXPORTER_OTLP_ENDPOINT": ""}):
                telemetry.configure_tracing()
            strands.assert_not_called()
            with patch.dict(
                os.environ, {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:5001"}
            ):
                telemetry.configure_tracing()
            strands.return_value.setup_otlp_exporter.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
