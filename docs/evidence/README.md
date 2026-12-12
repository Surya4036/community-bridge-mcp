# Verification scripts

Small throwaway scripts that produced the SDK and SQLite findings recorded as R1 to R9 in `../DECISIONS.md`.
They are not part of the test suite. Run one with `uv run python docs/evidence/<name>.py`.

| Script | Finding |
|---|---|
| `check_mcp.py` | Lax integer coercion; raised errors arrive as plain text; a returned error result keeps structured content (R2, R3) |
| `check_sqlite.py` | Explicit `BEGIN IMMEDIATE` takes the write lock; the implicit transaction starts only at the first write (R4) |
| `stdio_server.py`, `stdio_client.py` | The same behavior over real stdio, logs on stderr, startup refusal (R7) |
| `check_validation.py` | A server subclass can turn schema rejections into structured `VALIDATION_ERROR` (R8) |
| `check_extras.py` | Tool annotations are supported; extra arguments are ignored (R9) |
