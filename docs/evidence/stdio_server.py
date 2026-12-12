"""Minimal stdio server: identity from env, logs to stderr, strict int, structured error."""
import logging
import os
import sys
from typing import Annotated

from pydantic import BaseModel, Field

from mcp import types
from mcp.server.mcpserver import MCPServer

logging.basicConfig(stream=sys.stderr, level=logging.INFO)
log = logging.getLogger("check")

staff = os.environ.get("CB_STAFF_ID")
if staff not in {"staff-north-caseworker"}:
    print(f"unknown or missing CB_STAFF_ID: {staff!r}", file=sys.stderr)
    sys.exit(2)

app = MCPServer("stdio-check")


class Out(BaseModel):
    caller: str
    amount_cents: int


@app.tool()
def create(amount_cents: Annotated[int, Field(strict=True, gt=0, le=100_000_000)]) -> Out:
    log.info("create called by %s", staff)
    return Out(caller=staff, amount_cents=amount_cents)


@app.tool()
def fail() -> Out:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text="insufficient")],
        structured_content={"code": "INSUFFICIENT_FUNDS", "message": "short"},
        is_error=True,
    )


if __name__ == "__main__":
    app.run()  # default transport is stdio
