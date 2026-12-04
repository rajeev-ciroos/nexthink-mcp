from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from ..client import EXECUTE_ROW_LIMIT, QueryResult
from .context import LATENCY, AppContext, bounded

EXPORT_MAX_ROWS = 10_000


def _result(res: QueryResult, max_rows: int, parameters: dict[str, str]) -> dict:
    out = {
        "queryId": res.query_id, "parameters": parameters, "executedAt": res.executed_at, "rowCount": len(res.rows),
        "totalRows": res.total_rows, "maxRows": max_rows, "truncated": res.truncated, "rows": res.rows,
    }
    # executedQuery (the NQL text) is not returned: saved queries can hard-code user names or emails.
    return out


def register(mcp: FastMCP, ctx: AppContext) -> None:
    @mcp.tool(description=(
        "List the saved Nexthink queries this server is allowed to run. Each entry has a queryId, a description of what "
        "it returns, the parameters it requires (name, description, example) and the fields in each row. Call this first, "
        "pick a query, then call run_saved_query. Nexthink only runs queries an admin has saved; there is no free-form "
        "NQL. Limits: returns the whole catalog. " + LATENCY
    ))
    async def list_saved_queries() -> dict:
        queries = [q.public() for q in ctx.catalog.queries.values()]
        return {"count": len(queries), "queries": queries}

    @mcp.tool(description=(
        "Run one saved Nexthink query from list_saved_queries and return its rows. query_id must be a catalog queryId "
        "(e.g. '#example_health'); parameters must contain exactly the parameters that query declares, as "
        "name -> string value. Values must not contain quotes, backslashes, pipes or backticks. Returns rows as objects "
        "keyed by field name; known personal-data columns (user names, UPNs, emails) are filtered by field name. "
        f"Limits: max_rows default 100, max {EXECUTE_ROW_LIMIT}; Nexthink itself returns at most {EXECUTE_ROW_LIMIT} rows "
        "synchronously. When `truncated` is true, more rows exist: raise max_rows or use export_saved_query. Read-only. "
        + LATENCY
    ))
    async def run_saved_query(query_id: str, parameters: dict[str, str] | None = None, max_rows: int = 100) -> dict:
        bounded("max_rows", max_rows, 1, EXECUTE_ROW_LIMIT)
        _, values = ctx.catalog.bind(query_id, parameters)
        res = await ctx.client.execute(query_id, values, max_rows)
        out = _result(res, max_rows, values)
        out["nexthinkRowLimitReached"] = res.total_rows >= EXECUTE_ROW_LIMIT
        return out

    @mcp.tool(description=(
        "Run one saved Nexthink query through Nexthink's asynchronous export, for results larger than run_saved_query's "
        f"{EXECUTE_ROW_LIMIT}-row limit. Same query_id and parameters rules as run_saved_query. Slower: Nexthink prepares "
        "a CSV file that this server downloads. All values come back as strings; known personal-data columns are filtered by field name. "
        f"Limits: max_rows default 1000, max {EXPORT_MAX_ROWS}; `truncated` is true when the file has more rows, and "
        "totalRows gives the full count. Times out after about 2 minutes. Read-only. " + LATENCY
    ))
    async def export_saved_query(query_id: str, parameters: dict[str, str] | None = None, max_rows: int = 1000) -> dict:
        bounded("max_rows", max_rows, 1, EXPORT_MAX_ROWS)
        _, values = ctx.catalog.bind(query_id, parameters)
        return _result(await ctx.client.export(query_id, values, max_rows), max_rows, values)
