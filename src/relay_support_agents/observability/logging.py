"""Structured JSON logging with request and trace IDs (engineering standards §2, design §13).

Use `get_logger(__name__)` everywhere instead of `print()`. Wrap each request or
conversation turn in `log_context(...)` so every record it writes carries the IDs.
Inside an OpenTelemetry span, a record carries that span's trace and span IDs, so a log
line in CloudWatch leads to its trace in Langfuse. Text is redacted (`redaction`).
"""

import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace

from relay_support_agents.observability.redaction import redact_attributes, redact_text

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_trace_id: ContextVar[str | None] = ContextVar("trace_id", default=None)

# Attributes every LogRecord has; anything else was passed through `extra=`.
_RESERVED = frozenset(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    """Formats a record as one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        trace_id, span_id = span_ids()
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
            "request_id": _request_id.get(),
            "trace_id": trace_id or _trace_id.get(),
            "span_id": span_id,
        }
        extras = {k: v for k, v in vars(record).items() if k not in _RESERVED}
        entry.update(redact_attributes(extras))
        if record.exc_info:
            entry["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def span_ids() -> tuple[str | None, str | None]:
    """The current OpenTelemetry trace and span IDs as hex, or None outside a span."""
    context = trace.get_current_span().get_span_context()
    if not context.is_valid:
        return None, None
    return format(context.trace_id, "032x"), format(context.span_id, "016x")


def configure_logging(level: str = "INFO") -> None:
    """Send JSON logs to stderr. Call once at process startup."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)


def get_logger(name: str) -> logging.Logger:
    """Return a standard logger; configure_logging decides how it is formatted."""
    return logging.getLogger(name)


@contextmanager
def log_context(*, request_id: str | None = None, trace_id: str | None = None) -> Iterator[None]:
    """Attach request and trace IDs to every log record written inside the block."""
    request_token = _request_id.set(request_id)
    trace_token = _trace_id.set(trace_id)
    try:
        yield
    finally:
        _request_id.reset(request_token)
        _trace_id.reset(trace_token)
