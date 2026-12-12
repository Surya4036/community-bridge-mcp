"""MCP server over stdio (SPEC section 4). `cb-server` entry point.

The caller is resolved once at startup from CB_STAFF_ID (SEC-1) and captured by every tool; no tool
accepts identity, role or nonprofit as an argument (SEC-4). Business failures are returned as
structured CallToolResult errors (R3), and SDK argument rejections are converted to the same shape (D32).
stdout carries only MCP protocol messages; logs go to stderr or CB_LOG_FILE (NFR-4).
"""

import json
import logging
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Annotated, Any, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field, StringConstraints, ValidationError

from community_bridge import config, service
from community_bridge.db import connect
from community_bridge.errors import BusinessError, ErrorCode
from community_bridge.identity import Caller, IdentityError, resolve_caller
from community_bridge.models import (
    ApproveResult,
    Category,
    CreateResult,
    FundingSummary,
    FundList,
    ParticipantPage,
    PaymentResult,
    RejectResult,
    RequestDetail,
    RequestPage,
    Status,
    WhoAmI,
)
from community_bridge.money import MAX_AMOUNT_CENTS

log = logging.getLogger("community_bridge")

T = TypeVar("T")

# ---------- argument types (advertised as JSON Schema) ----------

Id = Annotated[str, Field(min_length=1, max_length=service.ID_MAX_LENGTH)]
AmountCents = Annotated[
    int,
    Field(strict=True, gt=0, le=MAX_AMOUNT_CENTS, description="Amount in integer US cents, for example 30000 for $300.00"),
]
Description = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=service.TEXT_MAX_LENGTH, pattern=r"^[^\u0000]*$"),
]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=service.TEXT_MAX_LENGTH)]
IdempotencyKey = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
NameFilter = Annotated[str, Field(min_length=1, max_length=service.NAME_FILTER_MAX_LENGTH)]
Limit = Annotated[int, Field(strict=True, ge=1, le=service.MAX_LIMIT)]
Offset = Annotated[int, Field(strict=True, ge=0, le=service.MAX_OFFSET)]

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
CREATE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
TRANSITION = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def error_result(body: dict[str, Any]) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(body))],
        structured_content=body,
        is_error=True,
    )


class CBServer(MCPServer):
    """Converts SDK argument-validation failures into structured VALIDATION_ERROR results (D32)."""

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            if isinstance(exc, UnexpectedToolError) or not isinstance(exc.__cause__, ValidationError):
                raise
            fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.__cause__.errors()})
            log.info("tool=%s result=%s fields=%s", name, ErrorCode.VALIDATION_ERROR, fields)
            return error_result(
                {"code": str(ErrorCode.VALIDATION_ERROR), "message": "Invalid arguments", "fields": fields}
            )


def build_server(caller: Caller, db_path: Path) -> CBServer:
    server = CBServer(
        "community-bridge",
        instructions=(
            "Emergency assistance funding for one nonprofit. The caller's identity, role and nonprofit are fixed "
            "by the server; call whoami to see them. Money is integer US cents."
        ),
    )

    def run(tool: str, fn: Callable[[sqlite3.Connection], T]) -> T | CallToolResult:
        # One connection per call: the SDK runs sync tools in worker threads.
        try:
            with closing(connect(db_path)) as conn:
                result = fn(conn)
        except BusinessError as exc:
            log.info("tool=%s caller=%s result=%s", tool, caller.staff_id, exc.code)
            return error_result(exc.to_dict())
        except Exception as exc:  # noqa: BLE001 - includes failures opening or using the database
            # Only the exception type is logged: messages can carry stored text (SEC-6).
            log.error("tool=%s caller=%s result=%s error=%s", tool, caller.staff_id,
                      ErrorCode.INTERNAL_ERROR, type(exc).__name__)
            return error_result({
                "code": str(ErrorCode.INTERNAL_ERROR),
                "message": "Unexpected server error. No changes were made; retrying is safe.",
            })
        log.info("tool=%s caller=%s result=ok", tool, caller.staff_id)
        return result

    @server.tool(annotations=READ_ONLY)
    def whoami() -> WhoAmI:
        """Return the caller's staff ID, role and nonprofit. Identity is set by the server, not by arguments."""
        log.info("tool=whoami caller=%s result=ok", caller.staff_id)
        return service.whoami(caller)

    @server.tool(annotations=READ_ONLY)
    def list_participants(
        name_contains: NameFilter | None = None, limit: Limit = service.DEFAULT_LIMIT, offset: Offset = 0
    ) -> ParticipantPage:
        """List participants of the caller's nonprofit, optionally filtered by a case-insensitive name fragment."""
        return run("list_participants", lambda c: service.list_participants(c, caller, name_contains, limit, offset))

    @server.tool(annotations=READ_ONLY)
    def list_funds() -> FundList:
        """List the caller's nonprofit funds with allocated, committed, paid and available amounts in cents."""
        return run("list_funds", lambda c: service.list_funds(c, caller))

    @server.tool(annotations=READ_ONLY)
    def get_request(request_id: Id) -> RequestDetail:
        """Get one assistance request, its payment details and its status history."""
        return run("get_request", lambda c: service.get_request(c, caller, request_id))

    @server.tool(annotations=READ_ONLY)
    def list_requests(
        status: Status | None = None, fund_id: Id | None = None,
        limit: Limit = service.DEFAULT_LIMIT, offset: Offset = 0,
    ) -> RequestPage:
        """List assistance requests of the caller's nonprofit, newest first, optionally filtered by status and fund."""
        return run("list_requests", lambda c: service.list_requests(c, caller, status, fund_id, limit, offset))

    @server.tool(annotations=READ_ONLY)
    def get_funding_summary() -> FundingSummary:
        """Per-fund and total allocated, committed, paid and available amounts for the caller's nonprofit."""
        return run("get_funding_summary", lambda c: service.get_funding_summary(c, caller))

    @server.tool(annotations=CREATE)
    def create_request(
        participant_id: Id,
        fund_id: Id,
        category: Category,
        description: Description,
        amount_cents: AmountCents,
        idempotency_key: IdempotencyKey | None = None,
    ) -> CreateResult:
        """Case workers only. Submit a Pending assistance request. Reserves no money; approval does.
        Pass an idempotency_key to make retries safe: the same key and details return the original request."""
        return run(
            "create_request",
            lambda c: service.create_request(
                c, caller, participant_id=participant_id, fund_id=fund_id, category=category,
                description=description, amount_cents=amount_cents, idempotency_key=idempotency_key,
            ),
        )

    @server.tool(annotations=TRANSITION)
    def approve_request(request_id: Id) -> ApproveResult:
        """Program managers only. Approve a Pending request and reserve its full amount against its fund.
        Fails with INSUFFICIENT_FUNDS if the fund's available amount is too small. Safe to retry."""
        return run("approve_request", lambda c: service.approve_request(c, caller, request_id))

    @server.tool(annotations=TRANSITION)
    def reject_request(request_id: Id, reason: Reason | None = None) -> RejectResult:
        """Program managers only. Reject a Pending request with an optional reason. Funding is unchanged. Safe to retry."""
        return run("reject_request", lambda c: service.reject_request(c, caller, request_id, reason))

    @server.tool(annotations=TRANSITION)
    def record_payment(request_id: Id) -> PaymentResult:
        """Finance only. Record a simulated payment of the full amount of an Approved request.
        Moves the amount from committed to paid; available funding does not change. Succeeds once; safe to retry."""
        return run("record_payment", lambda c: service.record_payment(c, caller, request_id))

    return server


def configure_logging() -> None:
    path = config.log_file()
    handler: logging.Handler = logging.FileHandler(path) if path else logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)


def load_caller(db_path: Path) -> Caller:
    """Resolve CB_STAFF_ID, or exit non-zero with a message on stderr (SEC-1, AC-17, AC-29)."""
    if not db_path.exists():
        sys.stderr.write(f"Database not found at {db_path}. Run `uv run cb-reset` first.\n")
        raise SystemExit(2)
    try:
        with closing(connect(db_path)) as conn:
            return resolve_caller(conn, config.staff_id())
    except IdentityError as exc:
        sys.stderr.write(f"Refusing to start: {exc}. Set CB_STAFF_ID to a known staff ID.\n")
        raise SystemExit(2) from None
    except sqlite3.Error as exc:
        sys.stderr.write(f"Database at {db_path} is not usable ({exc}). Run `uv run cb-reset`.\n")
        raise SystemExit(2) from None


def main() -> None:
    configure_logging()
    db_path = config.db_path()
    caller = load_caller(db_path)
    log.info("starting caller=%s role=%s nonprofit=%s", caller.staff_id, caller.role, caller.nonprofit_id)
    build_server(caller, db_path).run()


if __name__ == "__main__":
    main()
