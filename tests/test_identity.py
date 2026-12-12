"""T3: identity resolution (SEC-1, AC-17 at unit level)."""

import sqlite3

import pytest

from community_bridge.identity import IdentityError, Role, resolve_caller

FIXTURES = {
    "staff-north-caseworker": (Role.CASE_WORKER, "np-north"),
    "staff-north-manager": (Role.PROGRAM_MANAGER, "np-north"),
    "staff-north-finance": (Role.FINANCE, "np-north"),
    "staff-south-caseworker": (Role.CASE_WORKER, "np-south"),
    "staff-south-manager": (Role.PROGRAM_MANAGER, "np-south"),
    "staff-south-finance": (Role.FINANCE, "np-south"),
}


@pytest.mark.parametrize(("staff_id", "expected"), FIXTURES.items())
def test_fixture_identities_resolve(conn: sqlite3.Connection, staff_id: str, expected: tuple) -> None:
    caller = resolve_caller(conn, staff_id)
    assert (caller.role, caller.nonprofit_id) == expected


@pytest.mark.parametrize("staff_id", [None, "", "   ", "staff-nobody", "STAFF-NORTH-MANAGER"])
def test_ac17_missing_or_unknown_identity_rejected(conn: sqlite3.Connection, staff_id: str | None) -> None:
    with pytest.raises(IdentityError):
        resolve_caller(conn, staff_id)
