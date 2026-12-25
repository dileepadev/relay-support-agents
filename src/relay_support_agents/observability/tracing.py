"""OpenTelemetry tracing, exported to Langfuse over OTLP (design §8.9, §13).

One trace per conversation turn. Spans follow the OpenTelemetry GenAI conventions
(`gen_ai.*`) and carry `langfuse.observation.type`, so Langfuse shows agents, tools,
generations and guards as such. Every attribute passes `redaction` twice: when it is set,
and again in `RedactingExporter` just before export, which also covers spans other
libraries create.

Tracing is off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set: the spans then go to
OpenTelemetry's no-op tracer, at almost no cost, which is how tests and evals run.
"""

import base64
import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from decimal import Decimal
from enum import StrEnum
from typing import Any

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Span
from opentelemetry.util.types import AttributeValue

from relay_support_agents.config import Settings
from relay_support_agents.observability.redaction import redact_attributes

TRACER_NAME = "relay_support_agents"
TRACES_PATH = "/v1/traces"


class Observation(StrEnum):
    """Langfuse's observation types (`langfuse.observation.type`)."""

    SPAN = "span"
    CHAIN = "chain"
    AGENT = "agent"
    TOOL = "tool"
    GENERATION = "generation"
    GUARDRAIL = "guardrail"


def tracer() -> trace.Tracer:
    """The app's tracer; a no-op until `configure_tracing` installs a provider."""
    return trace.get_tracer(TRACER_NAME)


def attribute(value: Any) -> AttributeValue:
    """An OpenTelemetry attribute value: numbers and text as they are, the rest as JSON."""
    if isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, Sequence) and all(isinstance(item, str) for item in value):
        return [str(item) for item in value]
    return json.dumps(value, default=str, sort_keys=True)


def set_attributes(span: Span, attributes: Mapping[str, Any]) -> None:
    """Redacted attributes on a span; None values are left out."""
    present = {key: value for key, value in attributes.items() if value is not None}
    for key, value in redact_attributes(present).items():
        span.set_attribute(key, attribute(value))


def add_event(name: str, attributes: Mapping[str, Any] | None = None) -> None:
    """A redacted event on the current span (a guard decision, an approval request)."""
    present = {key: value for key, value in (attributes or {}).items() if value is not None}
    redacted = {key: attribute(value) for key, value in redact_attributes(present).items()}
    trace.get_current_span().add_event(name, redacted)


@contextmanager
def span(
    name: str, kind: Observation, attributes: Mapping[str, Any] | None = None
) -> Iterator[Span]:
    """A child span of the current one, typed for Langfuse; exceptions are recorded."""
    with tracer().start_as_current_span(name) as current:
        set_attributes(current, {"langfuse.observation.type": kind.value, **(attributes or {})})
        yield current


def redacted(span_: ReadableSpan) -> ReadableSpan:
    """A copy of a finished span whose attributes and events are redacted."""
    events = [
        Event(event.name, redact_attributes(dict(event.attributes or {})), event.timestamp)
        for event in span_.events
    ]
    return ReadableSpan(
        name=span_.name,
        context=span_.context,
        parent=span_.parent,
        resource=span_.resource,
        attributes=redact_attributes(dict(span_.attributes or {})),
        events=events,
        links=span_.links,
        kind=span_.kind,
        status=span_.status,
        start_time=span_.start_time,
        end_time=span_.end_time,
        instrumentation_scope=span_.instrumentation_scope,
    )


class RedactingExporter(SpanExporter):
    """Redacts every span again before the wrapped exporter sends it."""

    def __init__(self, inner: SpanExporter) -> None:
        self._inner = inner

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._inner.export([redacted(item) for item in spans])

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)


def langfuse_headers(settings: Settings) -> dict[str, str]:
    """Basic auth with the project's key pair, and Langfuse's real-time ingestion header."""
    headers = {"x-langfuse-ingestion-version": "4"}
    if settings.langfuse_public_key and settings.langfuse_secret_key:
        pair = f"{settings.langfuse_public_key.get_secret_value()}:" + (
            settings.langfuse_secret_key.get_secret_value()
        )
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    return headers


def otlp_exporter(settings: Settings) -> SpanExporter | None:
    """The OTLP/HTTP exporter for the configured endpoint, or None when tracing is off."""
    endpoint = settings.otel_exporter_otlp_endpoint
    if not endpoint:
        return None
    url = endpoint.rstrip("/") + TRACES_PATH
    return OTLPSpanExporter(endpoint=url, headers=langfuse_headers(settings))


def configure_tracing(
    settings: Settings, service: str, exporter: SpanExporter | None = None
) -> TracerProvider | None:
    """Install the global tracer provider; call once at startup, `shutdown()` at exit."""
    exporter = exporter or otlp_exporter(settings)
    if exporter is None:
        return None
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(BatchSpanProcessor(RedactingExporter(exporter)))
    trace.set_tracer_provider(provider)
    return provider
