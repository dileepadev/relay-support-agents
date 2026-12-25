"""Switches and spend as the API's database role writes and reads them (#45)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from evals.sandbox import API_ROLE, TrialDatabase
from relay_support_agents.api.store import create_conversation
from relay_support_agents.domain.switches import Switch, add_spend, read_switches, set_switch

NOW = datetime(2026, 12, 25, 23, 59, tzinfo=UTC)


def test_spend_adds_up_per_conversation_and_per_utc_day(database: TrialDatabase) -> None:
    with database.connect(API_ROLE) as conn:
        first = create_conversation(conn, "C-101", "multi")
        second = create_conversation(conn, "C-104", "multi")
        add_spend(conn, first, Decimal("0.004"), NOW)
        add_spend(conn, second, Decimal("0.006"), NOW)
        add_spend(conn, first, Decimal("0.010"), NOW + timedelta(minutes=2))  # the next day
        add_spend(conn, first, Decimal(0), NOW)  # nothing to add
        today = read_switches(conn, NOW.date()).spent_today_usd
        tomorrow = read_switches(conn, (NOW + timedelta(days=1)).date()).spent_today_usd
        costs: dict[str, Decimal] = dict(
            conn.execute("SELECT id, cost_usd FROM conversations").fetchall()
        )
    assert (today, tomorrow) == (Decimal("0.010"), Decimal("0.010"))
    assert costs == {first: Decimal("0.014"), second: Decimal("0.006")}


def test_a_missing_switch_counts_as_off_and_a_change_names_the_lead(
    database: TrialDatabase,
) -> None:
    with database.connect() as owner:
        owner.execute("DELETE FROM feature_flags WHERE name = 'agent_enabled'")
    with database.connect(API_ROLE) as conn:
        missing = read_switches(conn, NOW.date())
        set_switch(conn, Switch.WRITE_TOOLS, False, "lee", NOW)
        changed = read_switches(conn, NOW.date())
    assert not missing.agent_enabled
    assert missing.write_tools_enabled
    assert not changed.write_tools_enabled
    assert changed.updated_by == "staff:lee"
