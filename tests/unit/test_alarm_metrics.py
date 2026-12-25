"""The alarm numbers are logged in CloudWatch's embedded metric format (#47)."""

import json
import logging
from datetime import UTC, datetime

from relay_support_agents.observability.alarm_metrics import (
    NAMESPACE,
    AlarmNumbers,
    emf_record,
)
from relay_support_agents.observability.logging import JsonFormatter

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
NUMBERS = AlarmNumbers(45.0, 3, 1, 2, 85.0)


def test_every_declared_metric_has_a_value_at_the_top_level() -> None:
    record = emf_record(NUMBERS, NOW)

    [directive] = record["_aws"]["CloudWatchMetrics"]
    names = [metric["Name"] for metric in directive["Metrics"]]
    assert directive["Namespace"] == NAMESPACE
    assert directive["Dimensions"] == [[]]
    assert record["_aws"]["Timestamp"] == 1_798_200_000_000
    assert {name: record[name] for name in names} == {
        "OldestPendingApprovalMinutes": 45.0,
        "ToolCalls": 3,
        "ToolErrors": 1,
        "SecurityEventsTotal": 2,
        "DailySpendPercentOfCap": 85.0,
    }


def test_the_json_log_line_keeps_the_record_intact() -> None:
    log = logging.makeLogRecord(
        {"name": "alarms", "levelname": "INFO", "msg": "alarm metrics", **emf_record(NUMBERS, NOW)}
    )

    line = json.loads(JsonFormatter().format(log))

    assert line["_aws"] == emf_record(NUMBERS, NOW)["_aws"]
    assert line["ToolErrors"] == 1
