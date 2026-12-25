"""Fixtures for every suite: spans are captured in memory, redacted as they would be exported."""

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from relay_support_agents.observability.tracing import RedactingExporter


@pytest.fixture(scope="session")
def span_exporter() -> InMemorySpanExporter:
    """One tracer provider for the session (OpenTelemetry allows one), exporting redacted."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(RedactingExporter(exporter)))
    trace.set_tracer_provider(provider)
    return exporter


@pytest.fixture
def spans(span_exporter: InMemorySpanExporter) -> InMemorySpanExporter:
    """The spans this test finishes, as they would be exported."""
    span_exporter.clear()
    return span_exporter
