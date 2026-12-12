"""T4: main workflow and reads (FR-1 to FR-7, FR-10, AC-01 to AC-04, AC-25, AC-26)."""

import sqlite3
from contextlib import closing
from pathlib import Path

from helpers import CW, FIN, NORTH_RENT, NORTH_UTILITIES, PM, create, fund

from community_bridge import service
from community_bridge.db import connect
from community_bridge.models import Status


def test_ac01_create_is_pending_and_reserves_nothing(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW), amount_cents=30_000)
    assert req.status == Status.PENDING
    assert req.amount_display == "$300.00"
    assert req.created_by == CW
    rent = fund(conn, as_staff(CW), NORTH_RENT)
    assert (rent.committed_cents, rent.available_cents) == (0, 1_000_000)


def test_ac02_ac03_approve_then_pay_matches_business_example(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW), amount_cents=30_000)

    approved = service.approve_request(conn, as_staff(PM), req.request_id)
    assert approved.already_applied is False
    assert approved.request.status == Status.APPROVED
    assert approved.request.decided_by == PM
    assert (approved.fund.committed_cents, approved.fund.paid_cents, approved.fund.available_cents) == (
        30_000, 0, 970_000,
    )

    paid = service.record_payment(conn, as_staff(FIN), req.request_id)
    assert paid.already_applied is False
    assert paid.request.status == Status.PAID
    assert paid.payment.reference.startswith("SIM-")
    assert paid.payment.amount_cents == 30_000
    assert paid.request.paid_by == FIN
    f = paid.fund
    assert (f.allocated_cents, f.committed_cents, f.paid_cents, f.available_cents) == (1_000_000, 0, 30_000, 970_000)
    assert (f.committed_display, f.paid_display, f.available_display) == ("$0.00", "$300.00", "$9,700.00")


def test_ac04_reject_keeps_funding_unchanged(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW))
    before = fund(conn, as_staff(PM), NORTH_RENT)
    result = service.reject_request(conn, as_staff(PM), req.request_id, reason="  Duplicate  ")
    assert result.request.status == Status.REJECTED
    assert result.request.rejection_reason == "Duplicate"
    assert fund(conn, as_staff(PM), NORTH_RENT) == before


def test_reject_without_reason_or_blank_reason_stores_null(conn: sqlite3.Connection, as_staff) -> None:
    a = create(conn, as_staff(CW))
    b = create(conn, as_staff(CW))
    assert service.reject_request(conn, as_staff(PM), a.request_id).request.rejection_reason is None
    assert service.reject_request(conn, as_staff(PM), b.request_id, reason="   ").request.rejection_reason is None


def test_ac25_history_lists_each_transition_in_order(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW))
    service.approve_request(conn, as_staff(PM), req.request_id)
    service.record_payment(conn, as_staff(FIN), req.request_id)
    detail = service.get_request(conn, as_staff(FIN), req.request_id)
    assert [(e.from_status, e.to_status, e.actor_staff_id) for e in detail.events] == [
        (None, Status.PENDING, CW),
        (Status.PENDING, Status.APPROVED, PM),
        (Status.APPROVED, Status.PAID, FIN),
    ]
    assert detail.request.payment_reference is not None


def test_ac39_request_and_history_share_a_snapshot(conn: sqlite3.Connection, db_path: Path, as_staff) -> None:
    worker, manager = as_staff(CW), as_staff(PM)
    request_id = create(conn, worker).request_id
    approvals = []

    with closing(connect(db_path)) as writer:
        def approve_before_history_query(sql: str) -> None:
            # Commit on a separate connection after the request row has already been read.
            if "FROM request_events e" in sql:
                approvals.append(service.approve_request(writer, manager, request_id))

        conn.set_trace_callback(approve_before_history_query)
        try:
            during = service.get_request(conn, worker, request_id)
        finally:
            conn.set_trace_callback(None)

    assert len(approvals) == 1
    assert approvals[0].request.status == Status.APPROVED
    assert during.request.status == Status.PENDING
    assert [event.to_status for event in during.events] == [Status.PENDING]
    assert not conn.in_transaction

    after = service.get_request(conn, worker, request_id)
    assert after.request.status == Status.APPROVED
    assert [event.to_status for event in after.events] == [Status.PENDING, Status.APPROVED]


def test_ac26_list_requests_filters_orders_and_pages(conn: sqlite3.Connection, as_staff) -> None:
    cw, pm = as_staff(CW), as_staff(PM)
    r1 = create(conn, cw, fund_id=NORTH_RENT)
    r2 = create(conn, cw, fund_id=NORTH_UTILITIES, category="utilities")
    r3 = create(conn, cw, fund_id=NORTH_RENT)
    r4 = create(conn, cw, fund_id=NORTH_RENT)
    service.approve_request(conn, pm, r3.request_id)

    everything = service.list_requests(conn, cw)
    assert [r.request_id for r in everything.items] == [r4.request_id, r3.request_id, r2.request_id, r1.request_id]

    pending_rent = service.list_requests(conn, cw, status="pending", fund_id=NORTH_RENT)
    assert pending_rent.total == 2
    assert [r.request_id for r in pending_rent.items] == [r4.request_id, r1.request_id]

    page = service.list_requests(conn, cw, status="pending", fund_id=NORTH_RENT, limit=1, offset=1)
    assert (page.total, page.limit, page.offset) == (2, 1, 1)
    assert [r.request_id for r in page.items] == [r1.request_id]


def test_list_participants_filter_and_paging(conn: sqlite3.Connection, as_staff) -> None:
    cw = as_staff(CW)
    everyone = service.list_participants(conn, cw)
    assert everyone.total == 4
    assert [p.participant_id for p in everyone.items] == [f"part-north-00{n}" for n in range(1, 5)]
    match = service.list_participants(conn, cw, name_contains="n-003")
    assert [p.display_name for p in match.items] == ["Participant N-003"]
    assert service.list_participants(conn, cw, name_contains="%").total == 0
    page = service.list_participants(conn, cw, limit=2, offset=2)
    assert [p.participant_id for p in page.items] == ["part-north-003", "part-north-004"]


def test_funding_summary_totals(conn: sqlite3.Connection, as_staff) -> None:
    req = create(conn, as_staff(CW), amount_cents=30_000)
    service.approve_request(conn, as_staff(PM), req.request_id)
    summary = service.get_funding_summary(conn, as_staff(FIN))
    assert summary.nonprofit_id == "np-north"
    t = summary.totals
    assert (t.allocated_cents, t.committed_cents, t.paid_cents, t.available_cents) == (1_200_000, 30_000, 0, 1_170_000)
    assert t.available_display == "$11,700.00"
    assert [f.fund_id for f in summary.funds] == [NORTH_RENT, NORTH_UTILITIES]


def test_whoami(as_staff) -> None:
    me = service.whoami(as_staff(PM))
    assert (me.staff_id, me.role, me.nonprofit_id, me.nonprofit_name) == (
        PM, "program_manager", "np-north", "Community Bridge North",
    )
