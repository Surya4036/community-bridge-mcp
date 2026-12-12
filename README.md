# Community Bridge Emergency Assistance MCP Server

A headless MCP server for emergency assistance requests. Case workers submit requests, program managers approve or reject them, finance records simulated payments, and all staff can read requests and funding summaries. Staff can only reach their own nonprofit's records.

- Specification: [`docs/SPEC.md`](docs/SPEC.md) (v1.2)
- Implementation plan: [`docs/PLAN.md`](docs/PLAN.md)
- [Specification changes and the reasons for them](docs/CHANGELOG-SPEC.md)
- Decision log and verification evidence: [`docs/DECISIONS.md`](docs/DECISIONS.md), with the scripts behind its findings in [`docs/evidence/`](docs/evidence/)

## Setup, run and test

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.13 and the pinned dependencies (`mcp==2.3.0`, `pydantic==2.14.4`, `pytest==9.2.0`, all locked in `uv.lock`).

| Step | Command |
|---|---|
| Install | `uv sync` |
| Create and seed the database (repeatable, separate from startup) | `uv run cb-reset` |
| Start the stdio server as one identity | `CB_STAFF_ID=staff-north-caseworker uv run cb-server` |
| Run all tests | `uv run pytest` |
| Repeat concurrency tests 20 times | `CB_CONCURRENCY_ROUNDS=20 uv run pytest tests/test_concurrency.py` |
| Fault check (gate G2) | `uv run python tests/fault_check.py` |
| Scripted MCP client demo | `uv run cb-demo` |

Environment: `CB_STAFF_ID` (required for the server), `CB_DB_PATH` (default `data/community_bridge.db`), `CB_LOG_FILE` (default stderr).

This fresh repository imports the existing work in documentation, implementation, tests and submission-documentation commits. See [repository history](docs/HISTORY.md).

**Fixture identities.** `staff-north-caseworker`, `staff-north-manager`, `staff-north-finance`, `staff-south-caseworker`, `staff-south-manager`, `staff-south-finance`.

**Client configuration.** [`mcp-config.example.json`](mcp-config.example.json) has one `mcpServers` entry per identity. Replace the path with the repo's absolute path. Each stdio process serves exactly one identity, chosen by the launcher, so a client switches identity by switching server entries.

**Demo.** `uv run cb-demo` resets `data/demo.db` and launches the server three times. As the north case worker, it discovers the 10 tools, looks up a participant and fund, and creates a $300.00 request. As the program manager, it approves the request. As finance, it pays it and fetches the funding summary. It prints every call and structured result, ends with `Rent Relief allocated $10,000.00, committed $0.00, paid $300.00, available $9,700.00`, and exits non-zero on any mismatch.

## Verification results (actual)

Version 1.2 was verified on Windows with Python 3.13.18. The previous revision passed 174 tests on macOS.

| Check | Result |
|---|---|
| AC-39 to AC-41 regressions | All 11 cases failed before the fixes and passed after them |
| Full pytest suite | 185 passed on a standalone rerun. The first run passed 183 tests and timed out in two stdio subprocess launches for missing or empty identities. |
| Concurrency tests, 20 rounds per scenario | 60 passed |
| Fault check (`tests/fault_check.py`) | All six deliberate changes made at least one test fail |
| Clean Windows copy | Locked offline install from the local dependency cache, reset, and stdio demo all passed. Rent Relief ended with $9,700.00 available. |
| Live Codex MCP client | Three separate sessions submitted, approved, and paid a $300.00 synthetic request through MCP. The payment retry returned the original reference. The tool traces and a read-only SQLite check confirmed one payment and $9,700.00 available. |

## How competing approvals are handled

Every state-changing call runs inside one SQLite transaction opened with `BEGIN IMMEDIATE` (`db.write_transaction`). Connections use `autocommit=True`, so Python never opens its own deferred transaction. `BEGIN IMMEDIATE` takes SQLite's single write lock before any read. Inside the lock, `approve_request` re-reads the request status and fund totals, checks `amount ≤ allocated − committed − paid`, then updates the request (guarded by `WHERE status = 'pending'`) and the fund. A second approval waits on the lock (`busy_timeout` 5 s) and then sees the first one's reservation. The `funds` table also has a `CHECK (committed_cents + paid_cents <= allocated_cents)` backstop, and `payments.request_id` is `UNIQUE`.

**How this was verified** (`tests/test_concurrency.py`):
- Each competing call runs in a separate spawned process with its own connection, so the tests use SQLite's real file locking rather than Python threads.
- A barrier releases the processes together. A test hook (`service._after_checks_hook`) holds the lock for 200 ms after the checks, so the calls genuinely overlap.
- Scenarios:
  - Three $900 approvals against the $2,000 fund: exactly 2 succeed and 1 returns `INSUFFICIENT_FUNDS`, leaving $1,800 committed.
  - Two approvals of the same request: one applies and one returns `already_applied`.
  - Two payments of the same request: one applies, one returns `already_applied`, and one payment row exists.
- Each scenario passed 20 rounds in a row.
- The fault check shows the tests can actually fail. With the transaction removed, or switched to a deferred `BEGIN`, AC-11 fails.

## Requirement → code → test

Test names carry their acceptance-criterion ID (`docs/SPEC.md` Appendix C). AC-27 (fund totals equal the sums of request amounts) runs automatically after every test that uses a database, in the `db_path` fixture in `tests/conftest.py`.

| Req | Code | Tests |
|---|---|---|
| FR-1 lookup | `service.list_participants`, `list_funds` | `test_ac16_*`, `test_ac32_*`, `test_ac37_*`, `test_ac40_*`, `test_list_participants_filter_and_paging` |
| FR-2 create | `service.create_request` | `test_ac01_*`, `test_ac19_*`, `test_ac20_*`, `test_ac40_*` (service and MCP) |
| FR-3 approve | `service.approve_request` | `test_ac02_ac03_*`, `test_ac05_*`, `test_ac06_*`, `test_paid_amounts_still_count_against_available` |
| FR-4 reject | `service.reject_request` | `test_ac04_*`, `test_reject_without_reason_or_blank_reason_stores_null` |
| FR-5 pay | `service.record_payment` | `test_ac02_ac03_*`, `test_ac08_*`, `test_ac13_*` |
| FR-6 retrieve | `service.get_request`, `list_requests`, `db.read_snapshot` | `test_ac25_*`, `test_ac26_*`, `test_ac39_*`, `test_ac40_*` |
| FR-7 summary | `service.get_funding_summary` | `test_funding_summary_totals`, `test_ac30_*` |
| FR-8 repeats | status branches in approve, reject and pay | `test_ac07_*` to `test_ac10_*`, `test_ac12_*`, `test_already_applied_*` (2 tests) |
| FR-9 idempotency | idempotency branch in `create_request`; `UNIQUE (nonprofit_id, idempotency_key)` | `test_ac21_*`, `test_ac22_*`, `test_idempotency_key_unique_per_nonprofit` |
| FR-10 whoami | `service.whoami` | `test_ac33_*` (all 6 identities), `test_whoami` |
| FR-11 no edits | no edit tool exists | `test_ac34_*`, `test_ten_tools_with_schemas_and_annotations` |
| SEC-1 identity | `identity.resolve_caller`, `server.load_caller` | `test_ac17_*` (unit and stdio) |
| SEC-2 roles | `service._require_role` | `test_ac14_*` (service and full matrix through MCP), `test_ac24_*` |
| SEC-3 isolation | `nonprofit_id` in every query; composite foreign keys in `schema.sql`; per-nonprofit IDs | `test_ac15_*` (foreign vs missing IDs), `test_ac16_*`, `test_ac31_*`, `test_request_checks`, fault check |
| SEC-4 no granted permissions | no identity arguments; text stored as data | `test_ac23_*`, `test_ac24_*`, `test_ten_tools_*` |
| SEC-5 no change on failure | `db.write_transaction` rollback | `snapshot` before/after assertions in `test_ac05`, `ac09`, `ac14`, `ac15`, `ac18`, `ac20`, `ac22` |
| SEC-6 no leaks in errors or logs | fixed error messages; log format | `test_ac35_*`, `test_ac28_*` |
| NFR-1 integer cents | `money.py`; `INTEGER` columns in `STRICT` tables; `CHECK`s | `test_money.py` (including the AST no-float check), `test_ac18_*`, `test_fund_checks_*`, AC-27 fixture |
| NFR-2 atomicity | `db.write_transaction` | `test_ac11_*` to `test_ac13_*`, fault check |
| NFR-3 persistence and reset | `seed.reset_database`, `db.connect` | `test_ac29_*`, `test_ac41_*` |
| NFR-4 stdio, clean stdout | `server.configure_logging` | `test_ac28_*`, `test_ac30_*` |
| NFR-5 pinned dependencies | `pyproject.toml`, `uv.lock`, `.python-version` | no acceptance case; gate G3 fresh clone |
| A2 any category on any fund | no category-to-fund restriction | `test_ac38_*` |
| NFR-6 schemas and structured errors | `models.py`, `server.CBServer.call_tool`, `server.error_result`, tool connection and error handling | `test_ten_tools_*`, `test_every_business_error_code_*`, `test_ac18_*` (MCP), `test_ac36_*`, `test_ac40_*`, `test_ac41_*` |
| NFR-7 stable order | `ORDER BY created_at DESC, seq DESC` | `test_ac26_*` |

## AI-assisted approach

The initial work used Kiro. Codex later reviewed the assessment and implementation, added the AC-39 to AC-41 fixes and regression tests, and verified the server through live MCP client sessions. The spec came from a structured interview: the assistant asked one decision at a time, recommended an answer, and recorded each answer in `docs/DECISIONS.md`.

1. **Requirements and specification.**
   - *Context:* an external review of the decision log claimed the planned SDK ("FastMCP") coerces loose input, returns errors as plain text, and that Python's `sqlite3` might not take the `BEGIN IMMEDIATE` lock.
   - *Change:* the assistant tested each claim instead of accepting or rejecting it (`R1` to `R4`).
     - The coercion claim held: `"300"` and `300.0` became 300, and `true` became 1 cent. This led to strict money fields.
     - The error claim also held. This led to errors being returned as `CallToolResult`s, plus a subclass that converts schema rejections (D32).
     - The test also corrected our own plan. `mcp` 2.x renamed `FastMCP` to `MCPServer`, so D1 was wrong.
     - The `sqlite3` claim was only partly right. An explicit `BEGIN IMMEDIATE` does lock; the real risk is forgetting it.
   - *Evidence:* throwaway scripts run against a fresh `mcp==2.3.0` environment, over both in-memory and real stdio connections. The results are recorded in R7–R9.
2. **Implementation planning and coding.**
   - *Context:* the first design shared one SQLite connection per server process.
   - *Change:* reading the SDK source (`func_metadata.py`: `anyio.to_thread.run_sync`) showed that sync tools run in worker threads. Tools now open one connection per call.
   - *Change:* the concurrency tests could have passed by luck if the processes never actually overlapped. The assistant added a test hook that holds the lock for 200 ms, plus the fault check script.
   - *Evidence:* the current fault check catches all 6 faults, and the concurrency tests passed 20 of 20 rounds.
3. **Debugging and verification.**
   - *Context:* the first AC-27 invariant check was an autouse fixture. It errored on every test with "fixture value for db_path is not available", because pytest had already torn down `db_path`.
   - *Change:* the check moved into the `db_path` fixture's own teardown. On its next run, it caught a storage test that inserted a raw payment row without matching fund totals; that test now cleans up.
   - *Change:* the first "no floats in source" test matched the word "floats" in a docstring. It now walks the Python AST for real `float` use.
   - *Change:* a review of the finished server found that request IDs came from one global counter, so a south user's first request `REQ-000005` revealed that north had made four. The fix is per-nonprofit numbering (spec 1.1, AC-31). The new test and a new fault-check entry fail when the counter is made global again.
   - *Evidence:* the failing pytest output before each fix, and green runs after.

## Time spent

Actual active time was not recorded. The author needs to supply an honest estimate before final submission. The fresh repository's commit timestamps describe packaging and cannot measure the earlier work.

## Known limitations

- **Per-nonprofit IDs are sequential.** A user can count their own nonprofit's requests by ID, which is intended, but cannot learn another's volume.
- **Create without an `idempotency_key` is not retry-safe.** A retried call makes a duplicate Pending request. It has no financial effect, and a manager can reject it.
- **Extra tool arguments are silently ignored, not rejected.** This is SDK behavior (R9). `AC-24` shows they cannot change identity.
- **Schema validation runs before the role check**, in the SDK. An unauthorized caller with malformed arguments gets `VALIDATION_ERROR`, not `FORBIDDEN`. Neither changes state.
- **Structured schema errors rely on internal SDK behavior.** The `MCPServer` subclass depends on the SDK attaching the original Pydantic error as the cause of the error it raises. A test and the exact version pin guard this.
- **Concurrency was verified on one machine, on a local disk.** SQLite locking on network file systems was not tested.
- **The documentation is longer than the ~3-page target**, which was accepted (D28).

## Deferred work (next priorities)

1. Make `idempotency_key` required on create (SPEC open question 7).
2. Reject unknown tool arguments (`additionalProperties: false`).
3. Streamable HTTP transport with OAuth resource-server validation (SPEC section 8).
4. Business answers to the SPEC section 10 questions: category limits per fund, approval limits, reservation expiry, fund dates, participant eligibility, whether the category list is closed.
