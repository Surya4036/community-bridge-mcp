"""T5: competing approvals and payments from separate processes (NFR-2, AC-11 to AC-13).

Set CB_CONCURRENCY_ROUNDS to repeat each scenario (default 3; gate G2 uses 20).
"""

import multiprocessing as mp
import os
from contextlib import closing
from pathlib import Path

import concurrency_worker
import pytest
from helpers import CW, FIN, NORTH_RENT, NORTH_UTILITIES, PM, create, fund_invariant_violations

from community_bridge import service
from community_bridge.db import connect
from community_bridge.identity import resolve_caller
from community_bridge.seed import reset_database

ROUNDS = int(os.environ.get("CB_CONCURRENCY_ROUNDS", "3"))
HOLD_MS = 200
CTX = mp.get_context("spawn")


def race(db: Path, calls: list[tuple[str, str, str]]) -> list[str]:
    """Start one process per (staff_id, action, request_id) and release them together."""
    barrier = CTX.Barrier(len(calls))
    results = CTX.Queue()
    procs = [
        CTX.Process(target=concurrency_worker.run, args=(str(db), staff, action, rid, barrier, results, HOLD_MS))
        for staff, action, rid in calls
    ]
    for p in procs:
        p.start()
    outcomes = [results.get(timeout=60) for _ in procs]
    for p in procs:
        p.join(timeout=60)
        assert p.exitcode == 0
    return sorted(outcomes)


def fresh_db(tmp_path: Path, round_no: int) -> Path:
    db = tmp_path / f"race-{round_no}.db"
    reset_database(db)
    return db


@pytest.mark.parametrize("round_no", range(ROUNDS))
def test_ac11_competing_approvals_cannot_overspend(tmp_path: Path, round_no: int) -> None:
    db = fresh_db(tmp_path, round_no)
    with closing(connect(db)) as conn:
        cw = resolve_caller(conn, CW)
        ids = [create(conn, cw, 90_000, NORTH_UTILITIES, category="utilities").request_id for _ in range(3)]

    outcomes = race(db, [(PM, "approve", rid) for rid in ids])

    assert outcomes == ["INSUFFICIENT_FUNDS", "applied", "applied"]
    with closing(connect(db)) as conn:
        f = next(x for x in service.list_funds(conn, resolve_caller(conn, PM)).funds if x.fund_id == NORTH_UTILITIES)
        assert (f.committed_cents, f.available_cents) == (180_000, 20_000)
        assert fund_invariant_violations(conn) == []


@pytest.mark.parametrize("round_no", range(ROUNDS))
def test_ac12_same_request_approved_twice_concurrently(tmp_path: Path, round_no: int) -> None:
    db = fresh_db(tmp_path, round_no)
    with closing(connect(db)) as conn:
        rid = create(conn, resolve_caller(conn, CW), 30_000, NORTH_RENT).request_id

    outcomes = race(db, [(PM, "approve", rid), (PM, "approve", rid)])

    assert outcomes == ["already_applied", "applied"]
    with closing(connect(db)) as conn:
        f = next(x for x in service.list_funds(conn, resolve_caller(conn, PM)).funds if x.fund_id == NORTH_RENT)
        assert f.committed_cents == 30_000
        assert conn.execute("SELECT COUNT(*) FROM request_events WHERE to_status = 'approved'").fetchone()[0] == 1
        assert fund_invariant_violations(conn) == []


@pytest.mark.parametrize("round_no", range(ROUNDS))
def test_ac13_same_request_paid_twice_concurrently(tmp_path: Path, round_no: int) -> None:
    db = fresh_db(tmp_path, round_no)
    with closing(connect(db)) as conn:
        rid = create(conn, resolve_caller(conn, CW), 30_000, NORTH_RENT).request_id
        service.approve_request(conn, resolve_caller(conn, PM), rid)

    outcomes = race(db, [(FIN, "pay", rid), (FIN, "pay", rid)])

    assert outcomes == ["already_applied", "applied"]
    with closing(connect(db)) as conn:
        f = next(x for x in service.list_funds(conn, resolve_caller(conn, FIN)).funds if x.fund_id == NORTH_RENT)
        assert (f.committed_cents, f.paid_cents) == (0, 30_000)
        assert conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
        assert fund_invariant_violations(conn) == []
