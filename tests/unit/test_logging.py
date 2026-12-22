import json
import logging
import sys
from collections.abc import Iterator

import pytest

from relay_support_agents.observability.logging import (
    JsonFormatter,
    configure_logging,
    get_logger,
    log_context,
)


def format_record(record: logging.LogRecord) -> dict[str, object]:
    parsed: dict[str, object] = json.loads(JsonFormatter().format(record))
    return parsed


def make_record(msg: str = "hello", **extra: object) -> logging.LogRecord:
    record = logging.makeLogRecord({"name": "test", "levelname": "INFO", "msg": msg})
    record.__dict__.update(extra)
    return record


def test_record_is_one_json_object_with_ids_from_context() -> None:
    with log_context(request_id="req-1", trace_id="trace-1"):
        entry = format_record(make_record())

    assert entry["message"] == "hello"
    assert entry["level"] == "INFO"
    assert entry["request_id"] == "req-1"
    assert entry["trace_id"] == "trace-1"


def test_ids_are_cleared_after_the_context() -> None:
    with log_context(request_id="req-1"):
        pass

    entry = format_record(make_record())

    assert entry["request_id"] is None
    assert entry["trace_id"] is None


def test_extra_fields_are_included() -> None:
    entry = format_record(make_record(tool="get_order", result_code="OK"))

    assert entry["tool"] == "get_order"
    assert entry["result_code"] == "OK"


def test_exceptions_are_formatted() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.LogRecord("test", logging.ERROR, __file__, 1, "failed", None, None)
        record.exc_info = sys.exc_info()

    entry = format_record(record)

    assert "ValueError: boom" in str(entry["exc_info"])


@pytest.fixture
def restore_root_logger() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.mark.usefixtures("restore_root_logger")
def test_configure_logging_writes_json_to_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG")

    with log_context(request_id="req-2"):
        get_logger("relay").info("started", extra={"agent": "support"})

    entry = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert entry["request_id"] == "req-2"
    assert entry["agent"] == "support"
    assert logging.getLogger().level == logging.DEBUG
