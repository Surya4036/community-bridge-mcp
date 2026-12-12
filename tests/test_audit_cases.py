"""Acceptance cases added in spec v1.1 (AC-31 to AC-38) and the extra role/isolation coverage.

Each case closes a gap found when reviewing the first test set against SPEC Appendix C.
"""

import logging
import sqlite3
from pathlib import Path

import pytest
from helpers import (
    CW, FIN, NORTH_PARTICIPANT, NORTH_RENT, NORTH_UTILITIES, PM, S_CW, S_FIN, S_PM, SOUTH_PARTICIPANT, SOUTH_RENT,
    create, snapshot,
)
from test_mcp_tools import CREATE, Session

from community_bridge import service
from community_bridge.errors import BusinessError, ErrorCode

ALL_STAFF = [CW, PM, FIN, S_CW, S_PM, S_FIN]


@pytest.fixture
def as_session(db_path: Path):
    return lambda staff_id: Session(db_path, staff_id)


def test_ac31_ids_are_numbered_per_nonprofit(conn: sqlite3.Connection, as_staff) -> None:
    north_ids = []
    for _ in range(3):
        req = create(conn, as_staff(CW))
        service.approve_request(conn, as_staff(PM), req.request_id)
        paid = service.record_payment(conn, as_staff(FIN), req.request_id)
        north_ids.append((req.request_id, paid.payment.reference))
    assert north_ids == [(f"REQ-NORTH-00000{n}", f"SIM-NORTH-00000{n}") for n in (1, 2, 3)]

    south = create(conn, as_staff(S_CW), fund_id=SOUTH_RENT, participant_id=SOUTH_PARTICIPANT)
    service.approve_request(conn, as_staff(S_PM), south.request_id)
    south_paid = service.record_payment(conn, as_staff(S_FIN), south.request_id)
    assert south.request_id == "REQ-SOUTH-000001"
    assert south_paid.payment.reference == "SIM-SOUTH-000001"


def test_ac32_participant_lookup_by_name_for_every_role(as_session) -> None:
    for staff in (CW, PM, FIN):
        page = as_session(staff).ok("list_participants", {"name_contains": "n-00"})
        assert page["total"] == 4
        one = as_session(staff).ok("list_participants", {"name_contains": "N-003"})
        assert [p["participant_id"] for p in one["items"]] == ["part-north-003"]
    south = as_session(S_CW).ok("list_participants", {"name_contains": "N-003"})
    assert south["total"] == 0


@pytest.mark.parametrize(
    ("staff_id", "role", "nonprofit_id", "nonprofit_name"),
    [
        (CW, "case_worker", "np-north", "Community Bridge North"),
        (PM, "program_manager", "np-north", "Community Bridge North"),
        (FIN, "finance", "np-north", "Community Bridge North"),
        (S_CW, "case_worker", "np-south", "Community Bridge South"),
        (S_PM, "program_manager", "np-south", "Community Bridge South"),
        (S_FIN, "finance", "np-south", "Community Bridge South"),
    ],
)
def test_ac33_whoami_reports_each_fixture_identity(as_session, staff_id, role, nonprofit_id, nonprofit_name) -> None:
    me = as_session(staff_id).ok("whoami")
    assert (me["staff_id"], me["role"], me["nonprofit_id"], me["nonprofit_name"]) == (
        staff_id, role, nonprofit_id, nonprofit_name,
    )


def test_ac34_requests_cannot_be_edited(as_session, conn: sqlite3.Connection) -> None:
    session = as_session(CW)
    original = session.ok("create_request", CREATE)["request"]
    # No tool edits a request: the write tools are exactly create, approve, reject and pay.
    import asyncio

    from mcp import Client

    async def names():
        async with Client(session.server) as c:
            return {t.name for t in (await c.list_tools()).tools}

    write_tools = {n for n in asyncio.run(names()) if n not in {
        "whoami", "list_participants", "list_funds", "get_request", "list_requests", "get_funding_summary"}}
    assert write_tools == {"create_request", "approve_request", "reject_request", "record_payment"}

    # A full lifecycle changes status and decision fields only.
    as_session(PM).ok("approve_request", {"request_id": original["request_id"]})
    as_session(FIN).ok("record_payment", {"request_id": original["request_id"]})
    final = as_session(CW).ok("get_request", {"request_id": original["request_id"]})["request"]
    for field in ("participant_id", "fund_id", "category", "description", "amount_cents", "created_by", "created_at"):
        assert final[field] == original[field], field


def test_ac35_errors_and_logs_never_contain_submitted_text(as_session, caplog) -> None:
    secret = "ZZ-secret-free-text-ZZ"
    with caplog.at_level(logging.DEBUG):
        cw = as_session(CW)
        req = cw.ok("create_request", CREATE | {"description": secret})["request"]
        as_session(PM).ok("reject_request", {"request_id": req["request_id"], "reason": secret})
        errors = [
            cw.err("create_request", CREATE | {"description": secret, "amount_cents": "300"}),
            cw.err("create_request", CREATE | {"description": secret * 50}),
            as_session(PM).err("approve_request", {"request_id": secret}),
            as_session(S_PM).err("get_request", {"request_id": req["request_id"]}),
        ]
    assert [e["code"] for e in errors] == ["VALIDATION_ERROR", "VALIDATION_ERROR", "NOT_FOUND", "NOT_FOUND"]
    assert all(secret not in str(e) for e in errors)
    assert secret not in caplog.text


def test_ac36_unexpected_failure_is_a_structured_internal_error(as_session, conn: sqlite3.Connection, monkeypatch) -> None:
    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked: ZZ-secret")

    monkeypatch.setattr(service, "approve_request", locked)
    before = snapshot(conn)
    body = as_session(PM).err("approve_request", {"request_id": "REQ-NORTH-000001"})
    assert body["code"] == "INTERNAL_ERROR"
    assert "ZZ-secret" not in str(body)
    assert snapshot(conn) == before


@pytest.mark.parametrize("staff_id", ALL_STAFF)
def test_ac37_every_role_can_use_every_read_tool(as_session, staff_id: str) -> None:
    s = as_session(staff_id)
    assert s.ok("whoami")["staff_id"] == staff_id
    assert s.ok("list_participants")["total"] == 4
    assert len(s.ok("list_funds")["funds"]) == 2
    assert s.ok("list_requests")["items"] == []
    assert len(s.ok("get_funding_summary")["funds"]) == 2
    assert s.err("get_request", {"request_id": "REQ-NORTH-999999"})["code"] == "NOT_FOUND"


def test_ac38_any_category_can_draw_on_any_fund(conn: sqlite3.Connection, as_staff) -> None:
    rent_on_utilities = create(conn, as_staff(CW), amount_cents=10_000, fund_id=NORTH_UTILITIES, category="rent")
    transport_on_rent = create(conn, as_staff(CW), amount_cents=10_000, fund_id=NORTH_RENT, category="transportation")
    for req in (rent_on_utilities, transport_on_rent):
        assert service.approve_request(conn, as_staff(PM), req.request_id).request.status == "approved"


# Extra coverage for SEC-2 and SEC-3 (the earlier AC-14 and AC-15 tests sampled part of each matrix).

FORBIDDEN_PAIRS = [
    ("create_request", CREATE, CW, False), ("create_request", CREATE, PM, True), ("create_request", CREATE, FIN, True),
    ("approve_request", {"request_id": "REQ-NORTH-000001"}, CW, True),
    ("approve_request", {"request_id": "REQ-NORTH-000001"}, FIN, True),
    ("reject_request", {"request_id": "REQ-NORTH-000001"}, CW, True),
    ("reject_request", {"request_id": "REQ-NORTH-000001"}, FIN, True),
    ("record_payment", {"request_id": "REQ-NORTH-000001"}, CW, True),
    ("record_payment", {"request_id": "REQ-NORTH-000001"}, PM, True),
]


@pytest.mark.parametrize(("tool", "args", "staff_id", "forbidden"), FORBIDDEN_PAIRS)
def test_ac14_full_role_matrix_through_mcp(as_session, conn, tool, args, staff_id, forbidden) -> None:
    before = snapshot(conn)
    result = as_session(staff_id).call(tool, args)
    if forbidden:
        assert result.structured_content["code"] == "FORBIDDEN"
        assert snapshot(conn) == before
    else:
        assert result.is_error is False


@pytest.mark.parametrize(
    ("call", "south_staff"),
    [
        (service.get_request, S_CW),
        (service.approve_request, S_PM),
        (service.reject_request, S_PM),
        (service.record_payment, S_FIN),
    ],
)
def test_ac15_foreign_and_missing_request_ids_are_indistinguishable(conn, as_staff, call, south_staff) -> None:
    """SEC-3: another nonprofit's request ID must behave exactly like an ID that does not exist."""
    north = create(conn, as_staff(CW)).request_id
    service.approve_request(conn, as_staff(PM), north)
    bodies = []
    for request_id in (north, "REQ-NORTH-999999"):
        with pytest.raises(BusinessError) as exc:
            call(conn, as_staff(south_staff), request_id)
        assert exc.value.code == ErrorCode.NOT_FOUND
        bodies.append(exc.value.to_dict())
    assert bodies[0] == bodies[1]


@pytest.mark.parametrize("field", ["participant_id", "fund_id"])
def test_ac15_foreign_and_missing_create_ids_are_indistinguishable(conn: sqlite3.Connection, as_staff, field: str) -> None:
    foreign = {"participant_id": NORTH_PARTICIPANT, "fund_id": NORTH_RENT}[field]
    bodies = []
    for value in (foreign, "does-not-exist"):
        args = {"participant_id": SOUTH_PARTICIPANT, "fund_id": SOUTH_RENT} | {field: value}
        with pytest.raises(BusinessError) as exc:
            service.create_request(conn, as_staff(S_CW), category="rent", description="x", amount_cents=100, **args)
        assert exc.value.code == ErrorCode.NOT_FOUND
        bodies.append(exc.value.to_dict())
    assert bodies[0] == bodies[1]


def test_foreign_fund_filter_returns_an_empty_page(conn: sqlite3.Connection, as_staff) -> None:
    create(conn, as_staff(CW))
    page = service.list_requests(conn, as_staff(S_CW), fund_id=NORTH_RENT)
    assert (page.total, page.items) == (0, [])
