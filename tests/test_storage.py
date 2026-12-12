"""T2: schema constraints and reset (NFR-1, NFR-3, AC-29, SPEC section 3)."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from community_bridge.db import connect
from community_bridge.seed import reset_database

TABLES = ["nonprofits", "staff", "participants", "funds", "requests", "payments", "request_events"]


def snapshot(path: Path) -> dict[str, list[tuple]]:
    with closing(connect(path)) as c:
        return {t: [tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY 1")] for t in TABLES}


def test_ac29_reset_twice_gives_identical_state(tmp_path: Path) -> None:
    path = tmp_path / "r.db"
    reset_database(path)
    with closing(connect(path)) as c:
        c.execute(
            """INSERT INTO requests (seq, id, number, nonprofit_id, participant_id, fund_id, category, description,
               amount_cents, status, created_by, created_at)
               VALUES (1, 'REQ-NORTH-000001', 1, 'np-north', 'part-north-001', 'fund-north-rent', 'rent', 'x', 100,
               'pending', 'staff-north-caseworker', '2026-01-01T00:00:00+00:00')"""
        )
    first = snapshot(path)
    assert len(first["requests"]) == 1
    reset_database(path)
    second = snapshot(path)
    reset_database(path)
    assert second == snapshot(path)
    assert second["requests"] == []


def test_seed_contents(db_path: Path) -> None:
    s = snapshot(db_path)
    assert len(s["nonprofits"]) == 2
    assert len(s["staff"]) == 6
    assert len(s["participants"]) == 8
    funds = {r[0]: r[3] for r in s["funds"]}
    assert funds == {
        "fund-north-rent": 1_000_000,
        "fund-north-utilities": 200_000,
        "fund-south-rent": 1_000_000,
        "fund-south-utilities": 200_000,
    }


@pytest.mark.parametrize(
    "update",
    [
        "UPDATE funds SET committed_cents = -1 WHERE id = 'fund-north-rent'",
        "UPDATE funds SET paid_cents = -1 WHERE id = 'fund-north-rent'",
        "UPDATE funds SET committed_cents = 600000, paid_cents = 400001 WHERE id = 'fund-north-rent'",
        "UPDATE funds SET committed_cents = 1000001 WHERE id = 'fund-north-rent'",
        "UPDATE funds SET committed_cents = 1.5 WHERE id = 'fund-north-rent'",
    ],
)
def test_fund_checks_refuse_overspend_and_non_integers(conn: sqlite3.Connection, update: str) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(update)


def _insert_request(conn: sqlite3.Connection, **overrides: object) -> None:
    row = {
        "seq": 1,
        "id": "REQ-NORTH-000001",
        "number": 1,
        "nonprofit_id": "np-north",
        "participant_id": "part-north-001",
        "fund_id": "fund-north-rent",
        "category": "rent",
        "description": "x",
        "amount_cents": 100,
        "status": "pending",
        "created_by": "staff-north-caseworker",
        "created_at": "2026-01-01T00:00:00+00:00",
    } | overrides
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    conn.execute(f"INSERT INTO requests ({cols}) VALUES ({marks})", tuple(row.values()))


@pytest.mark.parametrize(
    "overrides",
    [
        {"fund_id": "fund-south-rent"},
        {"participant_id": "part-south-001"},
        {"amount_cents": 0},
        {"amount_cents": 100_000_001},
        {"category": "food"},
        {"status": "cancelled"},
        {"description": ""},
        {"description": "x" * 501},
        {"rejection_reason": ""},
        {"rejection_reason": "x" * 501},
        {"amount_cents": 1.5},
    ],
)
def test_request_checks(conn: sqlite3.Connection, overrides: dict) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        _insert_request(conn, **overrides)


def test_staff_role_check(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO staff VALUES ('staff-x', 'np-north', 'admin', 'X')")


def test_one_payment_per_request(conn: sqlite3.Connection) -> None:
    _insert_request(conn)
    payment = (
        "INSERT INTO payments (request_id, nonprofit_id, number, amount_cents, paid_by, paid_at, reference) "
        "VALUES ('REQ-NORTH-000001', 'np-north', ?, 100, 'staff-north-finance', 't', ?)"
    )
    conn.execute(payment, (1, "SIM-NORTH-000001"))
    with pytest.raises(sqlite3.IntegrityError):  # different number and reference: only request_id collides
        conn.execute(payment, (2, "SIM-NORTH-000002"))
    # Raw rows above bypass the business rules; remove them so the AC-27 invariant check stays meaningful.
    conn.execute("DELETE FROM payments")


def test_idempotency_key_unique_per_nonprofit(conn: sqlite3.Connection) -> None:
    _insert_request(conn, idempotency_key="k1")
    with pytest.raises(sqlite3.IntegrityError):
        _insert_request(conn, seq=2, id="REQ-NORTH-000002", number=2, idempotency_key="k1")


def test_connection_settings(conn: sqlite3.Connection) -> None:
    assert conn.autocommit is True
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
