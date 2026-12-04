"""Connect to the server like a real MCP client: list tools, check the connection, list and run the health-check query.

Prints statuses, counts and field names only, never row values.

  python scripts/smoke_client.py stdio
  python scripts/smoke_client.py http http://127.0.0.1:8000/mcp
"""
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client


async def call(session: ClientSession, name: str, args: dict) -> dict:
    res = await session.call_tool(name, args)
    text = res.content[0].text
    if res.isError:
        raise SystemExit(f"{name} failed: {text}")
    return json.loads(text)


async def run(session: ClientSession) -> None:
    await session.initialize()
    print("tools:", [t.name for t in (await session.list_tools()).tools])
    check = await call(session, "check_connection", {})
    print("check_connection:", check.get("status"), check.get("healthCheckQueryId"), check.get("error", ""))
    catalog = await call(session, "list_saved_queries", {})
    print("saved queries:", [q["queryId"] for q in catalog["queries"]])
    out = await call(session, "run_saved_query", {"query_id": check.get("healthCheckQueryId") or catalog["queries"][0]["queryId"], "max_rows": 5})
    print("run_saved_query:", out["queryId"], "rows:", out["rowCount"], "of", out["totalRows"], "fields:", sorted(out["rows"][0]) if out["rows"] else [])


async def main() -> None:
    if len(sys.argv) == 2 and sys.argv[1] == "stdio":
        # stdio servers do not inherit the full environment by default; pass it so the NEXTHINK_* settings arrive
        params = StdioServerParameters(command=sys.executable, args=["-m", "nexthink_mcp.server"], env=dict(os.environ))
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await run(s)
    elif len(sys.argv) == 3 and sys.argv[1] == "http":
        token = os.environ.get("NEXTHINK_MCP_AUTH_TOKEN")
        if not token:
            raise SystemExit("Set NEXTHINK_MCP_AUTH_TOKEN through approved secret storage.")
        headers = {"Authorization": f"Bearer {token}"}
        async with streamablehttp_client(sys.argv[2], headers=headers) as (r, w, _), ClientSession(r, w) as s:
            await run(s)
    else:
        raise SystemExit("Usage: smoke_client.py stdio | http <url>")


if __name__ == "__main__":
    asyncio.run(main())
