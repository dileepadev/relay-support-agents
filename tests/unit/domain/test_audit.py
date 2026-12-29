"""The hash chain detects any change and names the first broken row."""

import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from relay_support_agents.domain.audit import (
    GENESIS_HASH,
    ActorType,
    AuditEntry,
    AuditRow,
    Head,
    canonical_json,
    check_head,
    compute_row_hash,
    hash_args,
    verify_chain,
)

T0 = datetime(2026, 12, 22, 9, 30, 0, 123456, tzinfo=UTC)


def entry(n: int) -> AuditEntry:
    return AuditEntry(
        ts=T0 + timedelta(seconds=n),
        actor_type=ActorType.AGENT,
        actor_id="agent:actions",
        action="request_refund",
        args_hash=hash_args({"order_id": "HP-10101", "amount": Decimal("24.00"), "n": n}),
        result_code="OK",
        conversation_id="CV-1",
        policy_version="2026-11-01",
    )


def chain(length: int) -> list[AuditRow]:
    rows: list[AuditRow] = []
    prev = GENESIS_HASH
    for n in range(1, length + 1):
        row_hash = compute_row_hash(prev, entry(n))
        rows.append(AuditRow(id=n, entry=entry(n), prev_hash=prev, row_hash=row_hash))
        prev = row_hash
    return rows


def test_an_intact_chain_verifies() -> None:
    check = verify_chain(chain(5))

    assert check.ok
    assert check.rows_checked == 5


def test_an_empty_chain_verifies() -> None:
    assert verify_chain([]).ok


@pytest.mark.parametrize(
    "change",
    [
        {"result_code": "DENIED"},
        {"actor_id": "agent:support"},
        {"args_hash": hash_args({"order_id": "HP-10102"})},
        {"conversation_id": None},
        {"policy_version": "2027-01-01"},
        {"ts": T0},
    ],
    ids=["result", "actor", "args", "conversation", "policy-version", "time"],
)
def test_editing_any_field_breaks_that_row(change: dict[str, object]) -> None:
    rows = chain(5)
    rows[2] = replace(rows[2], entry=replace(rows[2].entry, **change))  # type: ignore[arg-type]

    check = verify_chain(rows)

    assert (check.first_broken_id, check.problem) == (
        3,
        "row_hash doesn't match the row's contents",
    )


def test_rehashing_an_edited_row_breaks_the_next_row() -> None:
    rows = chain(5)
    edited = replace(rows[1].entry, result_code="DENIED")
    rows[1] = replace(rows[1], entry=edited, row_hash=compute_row_hash(rows[1].prev_hash, edited))

    check = verify_chain(rows)

    assert (check.first_broken_id, check.problem) == (3, "prev_hash doesn't match the previous row")


def test_removing_a_middle_row_is_detected() -> None:
    rows = chain(5)
    del rows[2]

    assert verify_chain(rows).first_broken_id == 4


def test_swapping_rows_is_detected() -> None:
    rows = chain(4)
    rows[1], rows[2] = rows[2], rows[1]

    assert verify_chain(rows).first_broken_id == 3


def test_a_first_row_must_start_from_genesis() -> None:
    rows = chain(3)[1:]

    assert verify_chain(rows).first_broken_id == 2


def test_a_pruned_chain_verifies_from_its_anchor() -> None:
    rows = chain(5)
    anchor = rows[1].row_hash  # rows 1 and 2 were pruned; the anchor is row 2's hash

    assert verify_chain(rows[2:], anchor).ok


def test_a_wrong_anchor_breaks_the_first_kept_row() -> None:
    rows = chain(5)

    assert verify_chain(rows[2:], rows[0].row_hash).first_broken_id == 3


def test_the_hash_is_the_documented_formula() -> None:
    one = entry(1)
    payload = (
        '{"action":"request_refund","actor_id":"agent:actions","actor_type":"agent",'
        f'"args_hash":"{one.args_hash}","conversation_id":"CV-1",'
        '"policy_version":"2026-11-01","result_code":"OK",'
        '"ts":"2026-12-22T09:30:01.123456+00:00"}'
    )
    expected = hashlib.sha256((GENESIS_HASH + payload).encode()).hexdigest()

    assert compute_row_hash(GENESIS_HASH, one) == expected


def test_times_hash_the_same_in_any_timezone() -> None:
    elsewhere = replace(
        entry(1), ts=entry(1).ts.astimezone(timezone(timedelta(hours=5, minutes=30)))
    )

    assert compute_row_hash(GENESIS_HASH, elsewhere) == compute_row_hash(GENESIS_HASH, entry(1))


def test_naive_times_are_refused() -> None:
    with pytest.raises(ValueError, match="timezone"):
        compute_row_hash(GENESIS_HASH, replace(entry(1), ts=datetime(2026, 12, 22)))


def test_arguments_hash_regardless_of_key_order() -> None:
    assert hash_args({"a": 1, "b": "x"}) == hash_args({"b": "x", "a": 1})
    assert len(hash_args({"a": 1})) == 64


def test_canonical_json_refuses_unknown_types() -> None:
    assert canonical_json({"n": Decimal("1.50"), "t": T0}) == (
        b'{"n":"1.50","t":"2026-12-22T09:30:00.123456+00:00"}'
    )
    with pytest.raises(TypeError):
        canonical_json({"x": object()})


def head_of(row: AuditRow) -> Head:
    return Head(row.id, row.row_hash)


def test_a_head_reads_back_as_it_is_written() -> None:
    recorded = head_of(chain(3)[-1])

    assert Head.parse(str(recorded)) == recorded
    assert Head.parse(f" {recorded}\n") == recorded


@pytest.mark.parametrize(
    "text", ["", "3", "0:" + "a" * 64, "3:" + "a" * 63, "3:" + "A" * 64, "3:" + "g" * 64, "-3:x"]
)
def test_a_malformed_head_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="row_id"):
        Head.parse(text)


def test_a_chain_still_reaches_its_recorded_head() -> None:
    rows = chain(5)

    assert check_head(rows, None, head_of(rows[2])) is None
    assert check_head(rows, None, head_of(rows[-1])) is None


def test_rows_removed_from_the_end_name_the_recorded_head() -> None:
    rows = chain(5)

    assert verify_chain(rows[:3]).ok  # the chain alone can't tell
    assert check_head(rows[:3], None, head_of(rows[-1])) == "row 5, the recorded head, is missing"


def test_a_rewritten_head_row_is_detected() -> None:
    rows = chain(5)
    recorded = Head(5, hashlib.sha256(b"another row").hexdigest())

    assert check_head(rows, None, recorded) == "row 5's hash doesn't match the recorded head"


def test_a_head_that_retention_pruned_still_verifies() -> None:
    rows = chain(5)
    anchor = head_of(rows[2])  # rows 1 to 3 were pruned

    assert check_head(rows[3:], anchor, head_of(rows[0])) is None
    assert check_head(rows[3:], anchor, head_of(rows[2])) is None  # the anchor keeps its hash


def test_a_pruned_head_must_match_the_anchor_it_became() -> None:
    rows = chain(5)
    recorded = Head(3, hashlib.sha256(b"another row").hexdigest())

    assert check_head(rows[3:], head_of(rows[2]), recorded) is not None


def test_a_head_past_the_anchor_isnt_counted_as_pruned() -> None:
    rows = chain(5)

    assert check_head(rows[3:4], head_of(rows[2]), head_of(rows[-1])) is not None


@pytest.mark.parametrize("anchor_id", [1, 3, 5, 6])
def test_an_anchor_past_a_stored_row_cant_hide_removed_rows(anchor_id: int) -> None:
    rows = chain(5)
    forged = Head(anchor_id, GENESIS_HASH)  # the kept rows still verify from this hash

    assert verify_chain(rows[:3], forged.row_hash).ok
    assert check_head(rows[:3], forged, head_of(rows[-1])) == (
        f"the anchor, row {anchor_id}, isn't before row 1, the first one stored"
    )


def test_an_anchor_with_no_rows_after_it_isnt_retention() -> None:
    rows = chain(5)

    assert check_head([], head_of(rows[-1]), head_of(rows[-1])) == (
        "no row is stored after the anchor, row 5"
    )
