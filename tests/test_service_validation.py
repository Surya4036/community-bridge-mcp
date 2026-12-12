"""T4: input validation and create idempotency (NFR-1, FR-2, FR-9, AC-18 to AC-22 at service level)."""

import sqlite3

import pytest
from helpers import CW, NORTH_RENT, PM, create, snapshot

from community_bridge import service
from community_bridge.errors import BusinessError, ErrorCode


def _validation_fields(conn: sqlite3.Connection, fn) -> list[str]:
    before = snapshot(conn)
    with pytest.raises(BusinessError) as exc:
        fn()
    assert exc.value.code == ErrorCode.VALIDATION_ERROR
    assert snapshot(conn) == before
    return exc.value.extra["fields"]


@pytest.mark.parametrize("amount", ["300", 300.0, True, 0, -5, 100_000_001, None])
def test_ac18_bad_amounts_rejected(conn: sqlite3.Connection, as_staff, amount: object) -> None:
    fields = _validation_fields(conn, lambda: create(conn, as_staff(CW), amount_cents=amount))  # type: ignore[arg-type]
    assert fields == ["amount_cents"]


def test_ac19_maximum_amount_accepted(conn: sqlite3.Connection, as_staff) -> None:
    assert create(conn, as_staff(CW), amount_cents=100_000_000).amount_display == "$1,000,000.00"


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"category": "food"}, "category"),
        ({"description": ""}, "description"),
        ({"description": "    "}, "description"),
        ({"description": "x" * 501}, "description"),
        ({"participant_id": ""}, "participant_id"),
        ({"fund_id": "x" * 65}, "fund_id"),
        ({"idempotency_key": "has space"}, "idempotency_key"),
        ({"idempotency_key": "k" * 101}, "idempotency_key"),
    ],
)
def test_ac20_bad_create_fields_rejected(conn: sqlite3.Connection, as_staff, override: dict, field: str) -> None:
    assert _validation_fields(conn, lambda: create(conn, as_staff(CW), **override)) == [field]


def test_description_is_trimmed_and_500_chars_allowed(conn: sqlite3.Connection, as_staff) -> None:
    assert create(conn, as_staff(CW), description="  rent  ").description == "rent"
    assert len(create(conn, as_staff(CW), description=" " + "x" * 500 + " ").description) == 500


@pytest.mark.parametrize("description", ["\x00Rent", "Rent\x00assistance"])
def test_ac40_null_characters_in_description_rejected(conn: sqlite3.Connection, as_staff, description: str) -> None:
    assert _validation_fields(conn, lambda: create(conn, as_staff(CW), description=description)) == ["description"]


def test_validation_runs_before_role_check(conn: sqlite3.Connection, as_staff) -> None:
    assert _validation_fields(conn, lambda: create(conn, as_staff(PM), amount_cents=0)) == ["amount_cents"]


def test_reason_longer_than_500_rejected(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW))
    fields = _validation_fields(conn, lambda: service.reject_request(conn, as_staff(PM), req.request_id, "x" * 501))
    assert fields == ["reason"]


@pytest.mark.parametrize(("limit", "offset", "fields"), [(0, 0, ["limit"]), (201, 0, ["limit"]), (10, -1, ["offset"])])
def test_bad_paging_rejected(conn: sqlite3.Connection, as_staff, limit: int, offset: int, fields: list) -> None:
    assert _validation_fields(conn, lambda: service.list_requests(conn, as_staff(CW), limit=limit, offset=offset)) == fields


@pytest.mark.parametrize("list_records", [service.list_participants, service.list_requests])
def test_ac40_offset_above_sqlite_integer_range_rejected(conn: sqlite3.Connection, as_staff, list_records) -> None:
    caller = as_staff(CW)
    assert _validation_fields(conn, lambda: list_records(conn, caller, offset=2**63)) == ["offset"]


def test_bad_status_filter_rejected(conn: sqlite3.Connection, as_staff) -> None:
    assert _validation_fields(conn, lambda: service.list_requests(conn, as_staff(CW), status="done")) == ["status"]


def test_ac21_same_key_and_payload_returns_original(conn: sqlite3.Connection, as_staff) -> None:
    cw = as_staff(CW)
    first = service.create_request(
        conn, cw, participant_id="part-north-001", fund_id=NORTH_RENT, category="rent",
        description="March rent", amount_cents=30_000, idempotency_key="retry-1",
    )
    again = service.create_request(
        conn, cw, participant_id="part-north-001", fund_id=NORTH_RENT, category="rent",
        description="  March rent ", amount_cents=30_000, idempotency_key="retry-1",
    )
    assert first.already_applied is False
    assert again.already_applied is True
    assert again.request.request_id == first.request.request_id
    assert conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 1


@pytest.mark.parametrize(
    "change",
    [{"amount_cents": 30_001}, {"description": "April rent"}, {"category": "utilities"}, {"participant_id": "part-north-002"}],
)
def test_ac22_same_key_different_payload_conflicts(conn: sqlite3.Connection, as_staff, change: dict) -> None:
    cw = as_staff(CW)
    create(conn, cw, idempotency_key="retry-1")
    before = snapshot(conn)
    with pytest.raises(BusinessError) as exc:
        create(conn, cw, idempotency_key="retry-1", **change)
    assert exc.value.code == ErrorCode.IDEMPOTENCY_CONFLICT
    assert snapshot(conn) == before


def test_without_key_each_create_is_new(conn: sqlite3.Connection, as_staff) -> None:
    a = create(conn, as_staff(CW))
    b = create(conn, as_staff(CW))
    assert a.request_id != b.request_id
