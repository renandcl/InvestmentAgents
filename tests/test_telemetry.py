"""Offline acceptance for optional OTLP trace export."""

import json
import os
import unittest
from unittest.mock import patch

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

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

    def test_a_step_is_a_span_with_its_inputs_and_outputs(self) -> None:
        exporter, provider = InMemorySpanExporter(), TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        with patch.object(telemetry.trace, "get_tracer", provider.get_tracer):
            with telemetry.step("r1", "run", {"ticker": "AAPL"}):
                with telemetry.step("r1", "policy", {"misses": 0}) as outputs:
                    outputs["label"] = "BUY"
        policy, run = exporter.get_finished_spans()
        self.assertEqual(policy.parent.span_id, run.context.span_id)
        self.assertEqual(policy.attributes["run.id"], "r1")
        self.assertEqual(
            json.loads(policy.attributes["mlflow.spanInputs"]), {"misses": 0}
        )
        self.assertEqual(
            json.loads(policy.attributes["mlflow.spanOutputs"]), {"label": "BUY"}
        )


if __name__ == "__main__":
    unittest.main()
