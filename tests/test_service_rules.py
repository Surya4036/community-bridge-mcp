"""T4: funding limits and the state table (FR-3, FR-5, FR-8, AC-05 to AC-10)."""

import sqlite3

import pytest
from helpers import CW, FIN, NORTH_UTILITIES, PM, create, fund, snapshot

from community_bridge import service
from community_bridge.errors import BusinessError, ErrorCode
from community_bridge.models import Status


def test_ac05_insufficient_funds_keeps_request_pending(conn: sqlite3.Connection, as_staff) -> None:
    cw, pm = as_staff(CW), as_staff(PM)
    first = create(conn, cw, amount_cents=150_000, fund_id=NORTH_UTILITIES, category="utilities")
    second = create(conn, cw, amount_cents=60_000, fund_id=NORTH_UTILITIES, category="utilities")
    service.approve_request(conn, pm, first.request_id)
    before = snapshot(conn)

    with pytest.raises(BusinessError) as exc:
        service.approve_request(conn, pm, second.request_id)
    assert exc.value.code == ErrorCode.INSUFFICIENT_FUNDS
    assert exc.value.extra == {"available_cents": 50_000, "requested_cents": 60_000}
    assert snapshot(conn) == before
    assert service.get_request(conn, pm, second.request_id).request.status == Status.PENDING
    assert fund(conn, pm, NORTH_UTILITIES).committed_cents == 150_000


def test_ac06_exact_available_amount_can_be_approved(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW), amount_cents=200_000, fund_id=NORTH_UTILITIES, category="utilities")
    result = service.approve_request(conn, as_staff(PM), req.request_id)
    assert result.fund.available_cents == 0


def test_paid_amounts_still_count_against_available(conn: sqlite3.Connection, as_staff) -> None:
    cw, pm, fin = as_staff(CW), as_staff(PM), as_staff(FIN)
    a = create(conn, cw, amount_cents=150_000, fund_id=NORTH_UTILITIES, category="utilities")
    service.approve_request(conn, pm, a.request_id)
    service.record_payment(conn, fin, a.request_id)
    b = create(conn, cw, amount_cents=50_001, fund_id=NORTH_UTILITIES, category="utilities")
    with pytest.raises(BusinessError) as exc:
        service.approve_request(conn, pm, b.request_id)
    assert exc.value.code == ErrorCode.INSUFFICIENT_FUNDS
    assert exc.value.extra["available_cents"] == 50_000


def test_ac07_repeat_approval_is_already_applied(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW))
    first = service.approve_request(conn, as_staff(PM), req.request_id)
    before = snapshot(conn)
    again = service.approve_request(conn, as_staff(PM), req.request_id)
    assert again.already_applied is True
    assert again.request == first.request
    assert again.fund.committed_cents == 30_000
    assert snapshot(conn) == before


def test_ac08_repeat_payment_is_already_applied(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW))
    service.approve_request(conn, as_staff(PM), req.request_id)
    first = service.record_payment(conn, as_staff(FIN), req.request_id)
    before = snapshot(conn)
    again = service.record_payment(conn, as_staff(FIN), req.request_id)
    assert again.already_applied is True
    assert again.payment == first.payment
    assert again.fund.paid_cents == 30_000
    assert snapshot(conn) == before
    assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1


def _to_status(conn, as_staff, status: Status):
    req = create(conn, as_staff(CW))
    if status in (Status.APPROVED, Status.PAID):
        service.approve_request(conn, as_staff(PM), req.request_id)
    if status == Status.PAID:
        service.record_payment(conn, as_staff(FIN), req.request_id)
    if status == Status.REJECTED:
        service.reject_request(conn, as_staff(PM), req.request_id)
    return req.request_id


@pytest.mark.parametrize(
    ("status", "action", "actor"),
    [
        (Status.PENDING, "pay", FIN),
        (Status.REJECTED, "pay", FIN),
        (Status.REJECTED, "approve", PM),
        (Status.PAID, "approve", PM),
        (Status.APPROVED, "reject", PM),
        (Status.PAID, "reject", PM),
    ],
)
def test_ac09_disallowed_transitions_are_invalid_state(
    conn: sqlite3.Connection, as_staff, status: Status, action: str, actor: str
) -> None:
    request_id = _to_status(conn, as_staff, status)
    call = {
        "pay": service.record_payment,
        "approve": service.approve_request,
        "reject": service.reject_request,
    }[action]
    before = snapshot(conn)
    with pytest.raises(BusinessError) as exc:
        call(conn, as_staff(actor), request_id)
    assert exc.value.code == ErrorCode.INVALID_STATE
    assert exc.value.extra == {"current_status": status.value}
    assert snapshot(conn) == before


def test_ac10_repeat_reject_keeps_first_reason(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW))
    service.reject_request(conn, as_staff(PM), req.request_id, reason="Duplicate")
    before = snapshot(conn)
    again = service.reject_request(conn, as_staff(PM), req.request_id, reason="Different reason")
    assert again.already_applied is True
    assert again.request.rejection_reason == "Duplicate"
    assert snapshot(conn) == before


def test_already_applied_returns_original_actor_for_any_caller(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW))
    service.approve_request(conn, as_staff(PM), req.request_id)
    conn.execute("INSERT INTO staff VALUES ('staff-north-manager2', 'np-north', 'program_manager', 'North PM 2')")
    again = service.approve_request(conn, as_staff("staff-north-manager2"), req.request_id)
    assert again.already_applied is True
    assert again.request.decided_by == PM
