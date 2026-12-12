"""Business operations (SPEC sections 2 and 5). No MCP imports.

Every function takes the server-resolved Caller; identity never comes from arguments (SEC-1, SEC-4).
Check order: (1) validation, (2) role, (3) lookup scoped to the caller's nonprofit, (4) state, (5) funds.
Every state change runs inside one BEGIN IMMEDIATE transaction; any error rolls it back (SEC-5, NFR-2).
Every query on business tables filters by the caller's nonprofit_id (SEC-3).
"""

import re
import sqlite3
from datetime import UTC, datetime

from community_bridge.db import read_snapshot, write_transaction
from community_bridge.errors import BusinessError, ErrorCode, validation_error
from community_bridge.identity import Caller, Role
from community_bridge.models import (
    ApproveResult,
    Category,
    CreateResult,
    Event,
    Fund,
    FundingSummary,
    FundList,
    Participant,
    ParticipantPage,
    Payment,
    PaymentResult,
    RejectResult,
    Request,
    RequestDetail,
    RequestPage,
    Status,
    Totals,
    WhoAmI,
)
from community_bridge.money import MAX_AMOUNT_CENTS, format_cents, is_valid_amount

ID_MAX_LENGTH = 64
TEXT_MAX_LENGTH = 500
NAME_FILTER_MAX_LENGTH = 100
IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
MAX_OFFSET = 2**63 - 1


def _after_checks_hook() -> None:
    """Test seam: runs inside the write lock after all checks and before any write.

    A no-op in production. Concurrency tests replace it with a short sleep to force
    competing calls to overlap.
    """


def _nonprofit_code(conn: sqlite3.Connection, caller: Caller) -> str:
    return conn.execute("SELECT code FROM nonprofits WHERE id = ?", (caller.nonprofit_id,)).fetchone()["code"]


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


# ---------- validation helpers ----------


def _check_id(value: object, field: str) -> str:
    if type(value) is not str or not 1 <= len(value) <= ID_MAX_LENGTH:
        raise validation_error(f"{field} must be a string of 1 to {ID_MAX_LENGTH} characters", field)
    return value


def _check_page(limit: object, offset: object) -> tuple[int, int]:
    fields = []
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        fields.append("limit")
    if type(offset) is not int or not 0 <= offset <= MAX_OFFSET:
        fields.append("offset")
    if fields:
        raise validation_error(f"limit must be 1 to {MAX_LIMIT} and offset must be 0 to {MAX_OFFSET}", *fields)
    return limit, offset  # type: ignore[return-value]


def _check_enum(enum_type: type[Category] | type[Status], value: object, field: str):
    try:
        return enum_type(value)
    except ValueError:
        allowed = ", ".join(m.value for m in enum_type)
        raise validation_error(f"{field} must be one of: {allowed}", field) from None


def _require_role(caller: Caller, allowed: Role, action: str) -> None:
    if caller.role != allowed:
        raise BusinessError(ErrorCode.FORBIDDEN, f"Role '{caller.role}' may not {action}")


# ---------- row mapping ----------

_REQUEST_SELECT = """
SELECT r.id, r.participant_id, p.display_name AS participant_name, r.fund_id, f.name AS fund_name,
       r.category, r.description, r.amount_cents, r.status, r.created_by, r.created_at,
       r.decided_by, r.decided_at, r.rejection_reason,
       pay.paid_by, pay.paid_at, pay.reference AS payment_reference
FROM requests r
JOIN participants p ON p.id = r.participant_id
JOIN funds f ON f.id = r.fund_id
LEFT JOIN payments pay ON pay.request_id = r.id
"""


def _to_request(row: sqlite3.Row) -> Request:
    return Request(
        request_id=row["id"],
        participant_id=row["participant_id"],
        participant_name=row["participant_name"],
        fund_id=row["fund_id"],
        fund_name=row["fund_name"],
        category=Category(row["category"]),
        description=row["description"],
        amount_cents=row["amount_cents"],
        amount_display=format_cents(row["amount_cents"]),
        status=Status(row["status"]),
        created_by=row["created_by"],
        created_at=row["created_at"],
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
        rejection_reason=row["rejection_reason"],
        paid_by=row["paid_by"],
        paid_at=row["paid_at"],
        payment_reference=row["payment_reference"],
    )


def _load_request_row(conn: sqlite3.Connection, caller: Caller, request_id: str) -> sqlite3.Row:
    row = conn.execute(
        _REQUEST_SELECT + " WHERE r.id = ? AND r.nonprofit_id = ?", (request_id, caller.nonprofit_id)
    ).fetchone()
    if row is None:
        raise BusinessError(ErrorCode.NOT_FOUND, "Request not found")
    return row


def _load_request(conn: sqlite3.Connection, caller: Caller, request_id: str) -> Request:
    return _to_request(_load_request_row(conn, caller, request_id))


def _fund_from_row(row: sqlite3.Row) -> Fund:
    return Fund.from_totals(
        row["id"], row["name"], row["allocated_cents"], row["committed_cents"], row["paid_cents"]
    )


def _load_fund(conn: sqlite3.Connection, caller: Caller, fund_id: str) -> Fund:
    row = conn.execute(
        "SELECT id, name, allocated_cents, committed_cents, paid_cents FROM funds WHERE id = ? AND nonprofit_id = ?",
        (fund_id, caller.nonprofit_id),
    ).fetchone()
    if row is None:
        raise BusinessError(ErrorCode.NOT_FOUND, "Fund not found")
    return _fund_from_row(row)


def _load_payment(conn: sqlite3.Connection, caller: Caller, request_id: str) -> Payment:
    row = conn.execute(
        "SELECT reference, amount_cents, paid_by, paid_at FROM payments WHERE request_id = ? AND nonprofit_id = ?",
        (request_id, caller.nonprofit_id),
    ).fetchone()
    return Payment(
        reference=row["reference"],
        amount_cents=row["amount_cents"],
        amount_display=format_cents(row["amount_cents"]),
        paid_by=row["paid_by"],
        paid_at=row["paid_at"],
    )


def _add_event(
    conn: sqlite3.Connection, request_id: str, from_status: Status | None, to_status: Status,
    actor: str, at: str, note: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO request_events (request_id, from_status, to_status, actor_staff_id, at, note) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (request_id, from_status, to_status, actor, at, note),
    )


def _invalid_state(status: Status, action: str, required: Status) -> BusinessError:
    return BusinessError(
        ErrorCode.INVALID_STATE,
        f"Request is {status.value}; only {required.value} requests can be {action}",
        current_status=status.value,
    )


# ---------- reads (all roles) ----------


def whoami(caller: Caller) -> WhoAmI:
    return WhoAmI(
        staff_id=caller.staff_id,
        display_name=caller.display_name,
        role=caller.role.value,
        nonprofit_id=caller.nonprofit_id,
        nonprofit_name=caller.nonprofit_name,
    )


def list_participants(
    conn: sqlite3.Connection, caller: Caller, name_contains: str | None = None,
    limit: int = DEFAULT_LIMIT, offset: int = 0,
) -> ParticipantPage:
    if name_contains is not None and (
        type(name_contains) is not str or not 1 <= len(name_contains) <= NAME_FILTER_MAX_LENGTH
    ):
        raise validation_error(f"name_contains must be 1 to {NAME_FILTER_MAX_LENGTH} characters", "name_contains")
    limit, offset = _check_page(limit, offset)
    where, params = "nonprofit_id = ?", [caller.nonprofit_id]
    if name_contains is not None:
        where += " AND instr(lower(display_name), lower(?)) > 0"
        params.append(name_contains)
    total = conn.execute(f"SELECT COUNT(*) FROM participants WHERE {where}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT id, display_name FROM participants WHERE {where} ORDER BY id LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    items = [Participant(participant_id=r["id"], display_name=r["display_name"]) for r in rows]
    return ParticipantPage(items=items, total=total, limit=limit, offset=offset)


def _funds(conn: sqlite3.Connection, caller: Caller) -> list[Fund]:
    rows = conn.execute(
        "SELECT id, name, allocated_cents, committed_cents, paid_cents FROM funds WHERE nonprofit_id = ? ORDER BY id",
        (caller.nonprofit_id,),
    ).fetchall()
    return [_fund_from_row(r) for r in rows]


def list_funds(conn: sqlite3.Connection, caller: Caller) -> FundList:
    return FundList(funds=_funds(conn, caller))


def get_funding_summary(conn: sqlite3.Connection, caller: Caller) -> FundingSummary:
    funds = _funds(conn, caller)
    allocated = sum(f.allocated_cents for f in funds)
    committed = sum(f.committed_cents for f in funds)
    paid = sum(f.paid_cents for f in funds)
    available = allocated - committed - paid
    totals = Totals(
        allocated_cents=allocated,
        allocated_display=format_cents(allocated),
        committed_cents=committed,
        committed_display=format_cents(committed),
        paid_cents=paid,
        paid_display=format_cents(paid),
        available_cents=available,
        available_display=format_cents(available),
    )
    return FundingSummary(
        nonprofit_id=caller.nonprofit_id,
        nonprofit_name=caller.nonprofit_name,
        funds=funds,
        totals=totals,
        as_of=_now(),
    )


def get_request(conn: sqlite3.Connection, caller: Caller, request_id: str) -> RequestDetail:
    _check_id(request_id, "request_id")
    with read_snapshot(conn):
        request = _load_request(conn, caller, request_id)
        rows = conn.execute(
            """SELECT e.from_status, e.to_status, e.actor_staff_id, e.at, e.note
               FROM request_events e JOIN requests r ON r.id = e.request_id
               WHERE e.request_id = ? AND r.nonprofit_id = ? ORDER BY e.id""",
            (request_id, caller.nonprofit_id),
        ).fetchall()
    events = [
        Event(
            from_status=Status(r["from_status"]) if r["from_status"] else None,
            to_status=Status(r["to_status"]),
            actor_staff_id=r["actor_staff_id"],
            at=r["at"],
            note=r["note"],
        )
        for r in rows
    ]
    return RequestDetail(request=request, events=events)


def list_requests(
    conn: sqlite3.Connection, caller: Caller, status: str | None = None, fund_id: str | None = None,
    limit: int = DEFAULT_LIMIT, offset: int = 0,
) -> RequestPage:
    status_value = _check_enum(Status, status, "status") if status is not None else None
    if fund_id is not None:
        _check_id(fund_id, "fund_id")
    limit, offset = _check_page(limit, offset)
    where, params = "r.nonprofit_id = ?", [caller.nonprofit_id]
    if status_value is not None:
        where += " AND r.status = ?"
        params.append(status_value.value)
    if fund_id is not None:
        where += " AND r.fund_id = ?"
        params.append(fund_id)
    total = conn.execute(f"SELECT COUNT(*) FROM requests r WHERE {where}", params).fetchone()[0]
    rows = conn.execute(
        _REQUEST_SELECT + f" WHERE {where} ORDER BY r.created_at DESC, r.seq DESC LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    return RequestPage(items=[_to_request(r) for r in rows], total=total, limit=limit, offset=offset)


# ---------- writes ----------


def create_request(
    conn: sqlite3.Connection,
    caller: Caller,
    *,
    participant_id: str,
    fund_id: str,
    category: str,
    description: str,
    amount_cents: int,
    idempotency_key: str | None = None,
) -> CreateResult:
    """FR-2, FR-9. Creates a pending request; reserves no money."""
    _check_id(participant_id, "participant_id")
    _check_id(fund_id, "fund_id")
    category_value = _check_enum(Category, category, "category")
    if type(description) is not str or not 1 <= len(description.strip()) <= TEXT_MAX_LENGTH:
        raise validation_error(f"description must be 1 to {TEXT_MAX_LENGTH} characters after trimming", "description")
    if "\x00" in description:
        raise validation_error("description must not contain null characters", "description")
    description = description.strip()
    if not is_valid_amount(amount_cents):
        raise validation_error(f"amount_cents must be an integer from 1 to {MAX_AMOUNT_CENTS}", "amount_cents")
    if idempotency_key is not None and (
        type(idempotency_key) is not str or not IDEMPOTENCY_KEY_PATTERN.match(idempotency_key)
    ):
        raise validation_error("idempotency_key must be 1 to 100 characters of A-Z a-z 0-9 _ -", "idempotency_key")
    _require_role(caller, Role.CASE_WORKER, "create requests")

    with write_transaction(conn):
        if conn.execute(
            "SELECT 1 FROM participants WHERE id = ? AND nonprofit_id = ?", (participant_id, caller.nonprofit_id)
        ).fetchone() is None:
            raise BusinessError(ErrorCode.NOT_FOUND, "Participant not found")
        if conn.execute(
            "SELECT 1 FROM funds WHERE id = ? AND nonprofit_id = ?", (fund_id, caller.nonprofit_id)
        ).fetchone() is None:
            raise BusinessError(ErrorCode.NOT_FOUND, "Fund not found")

        if idempotency_key is not None:
            existing = conn.execute(
                """SELECT id, participant_id, fund_id, category, amount_cents, description FROM requests
                   WHERE nonprofit_id = ? AND idempotency_key = ?""",
                (caller.nonprofit_id, idempotency_key),
            ).fetchone()
            if existing is not None:
                same = (
                    existing["participant_id"], existing["fund_id"], existing["category"],
                    existing["amount_cents"], existing["description"],
                ) == (participant_id, fund_id, category_value.value, amount_cents, description)
                if not same:
                    raise BusinessError(
                        ErrorCode.IDEMPOTENCY_CONFLICT,
                        "idempotency_key was already used for a request with different details",
                    )
                return CreateResult(request=_load_request(conn, caller, existing["id"]), already_applied=True)

        # Numbering happens inside the write lock. Public IDs are numbered per nonprofit so one
        # nonprofit cannot infer another's volume (SEC-3); `seq` is only an internal ordering key.
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM requests").fetchone()[0]
        number = conn.execute(
            "SELECT COALESCE(MAX(number), 0) + 1 FROM requests WHERE nonprofit_id = ?", (caller.nonprofit_id,)
        ).fetchone()[0]
        request_id = f"REQ-{_nonprofit_code(conn, caller)}-{number:06d}"
        at = _now()
        conn.execute(
            """INSERT INTO requests (seq, id, number, nonprofit_id, participant_id, fund_id, category, description,
                   amount_cents, status, created_by, created_at, idempotency_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
            (seq, request_id, number, caller.nonprofit_id, participant_id, fund_id, category_value.value,
             description, amount_cents, caller.staff_id, at, idempotency_key),
        )
        _add_event(conn, request_id, None, Status.PENDING, caller.staff_id, at)
        return CreateResult(request=_load_request(conn, caller, request_id), already_applied=False)


def approve_request(conn: sqlite3.Connection, caller: Caller, request_id: str) -> ApproveResult:
    """FR-3, FR-8. Reserves the full amount atomically, or fails with INSUFFICIENT_FUNDS."""
    _check_id(request_id, "request_id")
    _require_role(caller, Role.PROGRAM_MANAGER, "approve requests")

    with write_transaction(conn):
        row = _load_request_row(conn, caller, request_id)
        status = Status(row["status"])
        if status == Status.APPROVED:
            return ApproveResult(
                request=_to_request(row), fund=_load_fund(conn, caller, row["fund_id"]), already_applied=True
            )
        if status != Status.PENDING:
            raise _invalid_state(status, "approved", Status.PENDING)

        fund = _load_fund(conn, caller, row["fund_id"])
        amount = row["amount_cents"]
        if amount > fund.available_cents:
            raise BusinessError(
                ErrorCode.INSUFFICIENT_FUNDS,
                "The fund does not have enough available funding for this request",
                available_cents=fund.available_cents,
                requested_cents=amount,
            )
        _after_checks_hook()

        at = _now()
        updated = conn.execute(
            """UPDATE requests SET status = 'approved', decided_by = ?, decided_at = ?
               WHERE id = ? AND nonprofit_id = ? AND status = 'pending'""",
            (caller.staff_id, at, request_id, caller.nonprofit_id),
        ).rowcount
        if updated != 1:
            raise RuntimeError("request changed during approval")
        conn.execute(
            "UPDATE funds SET committed_cents = committed_cents + ? WHERE id = ? AND nonprofit_id = ?",
            (amount, row["fund_id"], caller.nonprofit_id),
        )
        _add_event(conn, request_id, Status.PENDING, Status.APPROVED, caller.staff_id, at)
        return ApproveResult(
            request=_load_request(conn, caller, request_id),
            fund=_load_fund(conn, caller, row["fund_id"]),
            already_applied=False,
        )


def reject_request(
    conn: sqlite3.Connection, caller: Caller, request_id: str, reason: str | None = None
) -> RejectResult:
    """FR-4, FR-8. Rejects a pending request; funding is unchanged."""
    _check_id(request_id, "request_id")
    if reason is not None:
        if type(reason) is not str or len(reason.strip()) > TEXT_MAX_LENGTH:
            raise validation_error(f"reason must be at most {TEXT_MAX_LENGTH} characters after trimming", "reason")
        reason = reason.strip() or None
    _require_role(caller, Role.PROGRAM_MANAGER, "reject requests")

    with write_transaction(conn):
        row = _load_request_row(conn, caller, request_id)
        status = Status(row["status"])
        if status == Status.REJECTED:
            return RejectResult(request=_to_request(row), already_applied=True)
        if status != Status.PENDING:
            raise _invalid_state(status, "rejected", Status.PENDING)

        at = _now()
        updated = conn.execute(
            """UPDATE requests SET status = 'rejected', decided_by = ?, decided_at = ?, rejection_reason = ?
               WHERE id = ? AND nonprofit_id = ? AND status = 'pending'""",
            (caller.staff_id, at, reason, request_id, caller.nonprofit_id),
        ).rowcount
        if updated != 1:
            raise RuntimeError("request changed during rejection")
        _add_event(conn, request_id, Status.PENDING, Status.REJECTED, caller.staff_id, at, reason)
        return RejectResult(request=_load_request(conn, caller, request_id), already_applied=False)


def record_payment(conn: sqlite3.Connection, caller: Caller, request_id: str) -> PaymentResult:
    """FR-5, FR-8. Pays the full approved amount once; moves it from committed to paid."""
    _check_id(request_id, "request_id")
    _require_role(caller, Role.FINANCE, "record payments")

    with write_transaction(conn):
        row = _load_request_row(conn, caller, request_id)
        status = Status(row["status"])
        if status == Status.PAID:
            return PaymentResult(
                request=_to_request(row),
                payment=_load_payment(conn, caller, request_id),
                fund=_load_fund(conn, caller, row["fund_id"]),
                already_applied=True,
            )
        if status != Status.APPROVED:
            raise _invalid_state(status, "paid", Status.APPROVED)
        _after_checks_hook()

        amount = row["amount_cents"]
        at = _now()
        payment_id = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM payments").fetchone()[0]
        number = conn.execute(
            "SELECT COALESCE(MAX(number), 0) + 1 FROM payments WHERE nonprofit_id = ?", (caller.nonprofit_id,)
        ).fetchone()[0]
        conn.execute(
            """INSERT INTO payments (id, request_id, nonprofit_id, number, amount_cents, paid_by, paid_at, reference)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (payment_id, request_id, caller.nonprofit_id, number, amount, caller.staff_id, at,
             f"SIM-{_nonprofit_code(conn, caller)}-{number:06d}"),
        )
        updated = conn.execute(
            "UPDATE requests SET status = 'paid' WHERE id = ? AND nonprofit_id = ? AND status = 'approved'",
            (request_id, caller.nonprofit_id),
        ).rowcount
        if updated != 1:
            raise RuntimeError("request changed during payment")
        conn.execute(
            """UPDATE funds SET committed_cents = committed_cents - ?, paid_cents = paid_cents + ?
               WHERE id = ? AND nonprofit_id = ?""",
            (amount, amount, row["fund_id"], caller.nonprofit_id),
        )
        _add_event(conn, request_id, Status.APPROVED, Status.PAID, caller.staff_id, at)
        return PaymentResult(
            request=_load_request(conn, caller, request_id),
            payment=_load_payment(conn, caller, request_id),
            fund=_load_fund(conn, caller, row["fund_id"]),
            already_applied=False,
        )
