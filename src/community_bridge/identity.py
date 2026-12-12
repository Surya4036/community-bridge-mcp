"""Caller identity (SEC-1). Resolved once at startup from CB_STAFF_ID, never from tool arguments."""

import sqlite3
from dataclasses import dataclass
from enum import StrEnum


class Role(StrEnum):
    CASE_WORKER = "case_worker"
    PROGRAM_MANAGER = "program_manager"
    FINANCE = "finance"


@dataclass(frozen=True)
class Caller:
    staff_id: str
    display_name: str
    role: Role
    nonprofit_id: str
    nonprofit_name: str


class IdentityError(Exception):
    """CB_STAFF_ID is missing or does not match a known staff member."""


def resolve_caller(conn: sqlite3.Connection, staff_id: str | None) -> Caller:
    if staff_id is None or not staff_id.strip():
        raise IdentityError("CB_STAFF_ID is not set")
    row = conn.execute(
        """SELECT s.id, s.display_name, s.role, s.nonprofit_id, n.name AS nonprofit_name
           FROM staff s JOIN nonprofits n ON n.id = s.nonprofit_id
           WHERE s.id = ?""",
        (staff_id.strip(),),
    ).fetchone()
    if row is None:
        raise IdentityError(f"Unknown staff identity {staff_id.strip()!r}")
    return Caller(
        staff_id=row["id"],
        display_name=row["display_name"],
        role=Role(row["role"]),
        nonprofit_id=row["nonprofit_id"],
        nonprofit_name=row["nonprofit_name"],
    )
