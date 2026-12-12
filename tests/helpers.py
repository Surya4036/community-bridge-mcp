"""Test helpers shared by service, MCP and end-to-end tests."""

import sqlite3

from community_bridge import service
from community_bridge.identity import Caller
from community_bridge.models import Request

NORTH_RENT = "fund-north-rent"
NORTH_UTILITIES = "fund-north-utilities"
SOUTH_RENT = "fund-south-rent"
NORTH_PARTICIPANT = "part-north-001"
SOUTH_PARTICIPANT = "part-south-001"

CW, PM, FIN = "staff-north-caseworker", "staff-north-manager", "staff-north-finance"
S_CW, S_PM, S_FIN = "staff-south-caseworker", "staff-south-manager", "staff-south-finance"

BUSINESS_TABLES = ["funds", "requests", "payments", "request_events"]


def snapshot(conn: sqlite3.Connection) -> dict[str, list[tuple]]:
    """All business rows, for asserting that a failed call changed nothing (SEC-5)."""
    return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1")] for t in BUSINESS_TABLES}


def create(
    conn: sqlite3.Connection, caller: Caller, amount_cents: int = 30_000, fund_id: str = NORTH_RENT,
    participant_id: str = NORTH_PARTICIPANT, category: str = "rent", description: str = "March rent",
    idempotency_key: str | None = None,
) -> Request:
    return service.create_request(
        conn, caller, participant_id=participant_id, fund_id=fund_id, category=category,
        description=description, amount_cents=amount_cents, idempotency_key=idempotency_key,
    ).request


def fund(conn: sqlite3.Connection, caller: Caller, fund_id: str):
    return next(f for f in service.list_funds(conn, caller).funds if f.fund_id == fund_id)


def fund_invariant_violations(conn: sqlite3.Connection) -> list[str]:
    """AC-27: stored fund totals must equal the sums over the fund's requests and payments."""
    problems = []
    for f in conn.execute("SELECT id, committed_cents, paid_cents FROM funds"):
        committed = conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM requests WHERE fund_id = ? AND status = 'approved'", (f["id"],)
        ).fetchone()[0]
        paid = conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM requests WHERE fund_id = ? AND status = 'paid'", (f["id"],)
        ).fetchone()[0]
        payments = conn.execute(
            """SELECT COALESCE(SUM(p.amount_cents), 0) FROM payments p
               JOIN requests r ON r.id = p.request_id WHERE r.fund_id = ?""",
            (f["id"],),
        ).fetchone()[0]
        if (f["committed_cents"], f["paid_cents"]) != (committed, paid) or payments != paid:
            problems.append(
                f"{f['id']}: stored committed={f['committed_cents']} paid={f['paid_cents']}, "
                f"expected committed={committed} paid={paid}, payments={payments}"
            )
    return problems
