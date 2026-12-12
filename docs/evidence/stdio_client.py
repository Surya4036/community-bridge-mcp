"""Launch stdio_server.py as a subprocess and check behavior over real stdio."""
import asyncio
import os
import sys
from importlib.metadata import version

from mcp import Client, StdioServerParameters

HERE = os.path.dirname(os.path.abspath(__file__))


def params(staff):
    env = dict(os.environ)
    env.pop("CB_STAFF_ID", None)
    if staff:
        env["CB_STAFF_ID"] = staff
    return StdioServerParameters(command=sys.executable, args=[os.path.join(HERE, "stdio_server.py")], env=env)


async def main():
    print("mcp", version("mcp"), "pydantic", version("pydantic"), "python", sys.version.split()[0])
    async with Client(params("staff-north-caseworker")) as c:
        tools = await c.list_tools()
        print("tools:", [t.name for t in tools.tools])
        print("create output schema present:", tools.tools[0].output_schema is not None)
        for v in (300, "300", 300.0, True, 0, 100_000_001):
            r = await c.call_tool("create", {"amount_cents": v})
            print(f"create({v!r}): is_error={r.is_error} structured={r.structured_content}")
        r = await c.call_tool("fail", {})
        print(f"fail(): is_error={r.is_error} structured={r.structured_content}")
    for staff in (None, "staff-nobody"):
        try:
            async with Client(params(staff)) as c:
                await c.list_tools()
            print(f"identity {staff!r}: UNEXPECTEDLY CONNECTED")
        except BaseException as e:
            print(f"identity {staff!r}: connection failed as expected ({type(e).__name__})")


asyncio.run(main())
