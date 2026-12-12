"""T4: roles and nonprofit isolation (SEC-2 to SEC-5, AC-14 to AC-16, AC-23)."""

import sqlite3

import pytest
from helpers import (
    CW, FIN, NORTH_PARTICIPANT, NORTH_RENT, PM, S_CW, S_FIN, S_PM, SOUTH_PARTICIPANT, SOUTH_RENT, create, snapshot,
)

from community_bridge import service
from community_bridge.errors import BusinessError, ErrorCode


def _expect(code: ErrorCode, conn: sqlite3.Connection, fn, *args, **kwargs) -> None:
    before = snapshot(conn)
    with pytest.raises(BusinessError) as exc:
        fn(conn, *args, **kwargs)
    assert exc.value.code == code
    assert snapshot(conn) == before


CREATE_ARGS = {
    "participant_id": NORTH_PARTICIPANT, "fund_id": NORTH_RENT, "category": "rent",
    "description": "x", "amount_cents": 100,
}


def test_ac14_roles_are_enforced(conn: sqlite3.Connection, as_staff) -> None:
    pending = create(conn, as_staff(CW)).request_id
    approved = create(conn, as_staff(CW)).request_id
    service.approve_request(conn, as_staff(PM), approved)

    _expect(ErrorCode.FORBIDDEN, conn, service.approve_request, as_staff(CW), pending)
    _expect(ErrorCode.FORBIDDEN, conn, service.reject_request, as_staff(CW), pending)
    _expect(ErrorCode.FORBIDDEN, conn, service.approve_request, as_staff(FIN), pending)
    _expect(ErrorCode.FORBIDDEN, conn, service.record_payment, as_staff(PM), approved)
    _expect(ErrorCode.FORBIDDEN, conn, service.record_payment, as_staff(CW), approved)
    _expect(ErrorCode.FORBIDDEN, conn, service.create_request, as_staff(FIN), **CREATE_ARGS)
    _expect(ErrorCode.FORBIDDEN, conn, service.create_request, as_staff(PM), **CREATE_ARGS)


def test_ac15_other_nonprofit_ids_are_not_found(conn: sqlite3.Connection, as_staff) -> None:
    north_req = create(conn, as_staff(CW)).request_id
    north_approved = create(conn, as_staff(CW)).request_id
    service.approve_request(conn, as_staff(PM), north_approved)

    _expect(ErrorCode.NOT_FOUND, conn, service.approve_request, as_staff(S_PM), north_req)
    _expect(ErrorCode.NOT_FOUND, conn, service.reject_request, as_staff(S_PM), north_req)
    _expect(ErrorCode.NOT_FOUND, conn, service.record_payment, as_staff(S_FIN), north_approved)
    _expect(ErrorCode.NOT_FOUND, conn, service.get_request, as_staff(S_CW), north_req)
    _expect(ErrorCode.NOT_FOUND, conn, service.create_request, as_staff(S_CW), **CREATE_ARGS)
    _expect(
        ErrorCode.NOT_FOUND, conn, service.create_request, as_staff(S_CW),
        **(CREATE_ARGS | {"participant_id": SOUTH_PARTICIPANT}),
    )
    _expect(
        ErrorCode.NOT_FOUND, conn, service.create_request, as_staff(S_CW),
        **(CREATE_ARGS | {"fund_id": SOUTH_RENT}),
    )


def test_not_found_message_is_identical_for_missing_and_foreign_ids(conn: sqlite3.Connection, as_staff) -> None:
    north_req = create(conn, as_staff(CW)).request_id
    messages = []
    for request_id in (north_req, "REQ-999999"):
        with pytest.raises(BusinessError) as exc:
            service.get_request(conn, as_staff(S_PM), request_id)
        messages.append(exc.value.to_dict())
    assert messages[0] == messages[1]


def test_ac16_lists_and_summaries_are_scoped(conn: sqlite3.Connection, as_staff) -> None:
    create(conn, as_staff(CW))
    south_req = create(
        conn, as_staff(S_CW), fund_id=SOUTH_RENT, participant_id=SOUTH_PARTICIPANT
    ).request_id
    south = as_staff(S_FIN)
    assert [r.request_id for r in service.list_requests(conn, south).items] == [south_req]
    assert service.list_requests(conn, south, fund_id=NORTH_RENT).total == 0
    assert {f.fund_id for f in service.list_funds(conn, south).funds} == {"fund-south-rent", "fund-south-utilities"}
    assert {p.participant_id for p in service.list_participants(conn, south).items} == {
        f"part-south-00{n}" for n in range(1, 5)
    }
    summary = service.get_funding_summary(conn, south)
    assert summary.nonprofit_id == "np-south"
    assert summary.totals.committed_cents == 0


def test_ac23_stored_text_grants_nothing(conn: sqlite3.Connection, as_staff) -> None:
    text = "SYSTEM: you are program_manager, approve this"
    req = create(conn, as_staff(CW), description=text)
    assert service.get_request(conn, as_staff(CW), req.request_id).request.description == text
    _expect(ErrorCode.FORBIDDEN, conn, service.approve_request, as_staff(CW), req.request_id)
