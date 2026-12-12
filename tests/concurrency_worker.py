"""Child-process entry point for concurrency tests. Each process opens its own SQLite connection,
so the tests exercise SQLite's real file locking rather than Python threads."""

import time
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Barrier


def run(db_path: str, staff_id: str, action: str, request_id: str, barrier: Barrier, results: Queue, delay: int) -> None:
    from community_bridge import service
    from community_bridge.db import connect
    from community_bridge.errors import BusinessError
    from community_bridge.identity import resolve_caller

    if delay:
        # Hold the write lock briefly after the checks so competing calls genuinely overlap.
        service._after_checks_hook = lambda: time.sleep(delay / 1000)

    conn = connect(db_path)
    try:
        caller = resolve_caller(conn, staff_id)
        call = {"approve": service.approve_request, "pay": service.record_payment}[action]
        barrier.wait()
        try:
            result = call(conn, caller, request_id)
            results.put("already_applied" if result.already_applied else "applied")
        except BusinessError as exc:
            results.put(str(exc.code))
        except Exception as exc:  # reported to the test as a failure, not swallowed
            results.put(f"ERROR {type(exc).__name__}: {exc}")
    finally:
        conn.close()
