"""Check the saved-query catalog against a live Nexthink tenant.

Runs every catalog query once with its example parameters and compares the returned fields with the declared ones.
Reads NEXTHINK_BASE_URL / NEXTHINK_CLIENT_ID / NEXTHINK_CLIENT_SECRET (and optional NEXTHINK_QUERY_CATALOG) from the
environment. Prints statuses, row counts and field names only, never row values. Exits 1 if any query fails.

  python scripts/validate_catalog.py [--export]
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from nexthink_mcp.catalog import load_catalog
from nexthink_mcp.client import NexthinkClient
from nexthink_mcp.config import Settings
from nexthink_mcp.errors import NexthinkError


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--export", action="store_true", help="also run each query through the export API (slower)")
    args = parser.parse_args()
    settings = Settings.from_env()
    catalog = load_catalog(settings.query_catalog)
    client = NexthinkClient(settings)
    failures = 0
    for query in catalog.queries.values():
        params = {p.name: p.example for p in query.parameters}
        if any(v is None for v in params.values()):
            print(f"SKIP {query.id}: a parameter has no example")
            continue
        modes = [("execute", client.execute, 10)] + ([("export", client.export, 10)] if args.export else [])
        for mode, run, max_rows in modes:
            try:
                res = await run(query.id, params or None, max_rows)
            except NexthinkError as exc:
                failures += 1
                print(f"FAIL {query.id} {mode}: {exc}")
                continue
            got = set().union(*(r.keys() for r in res.rows)) if res.rows else set()
            missing = sorted(set(query.fields) - got) if res.rows else []
            undeclared = sorted(got - set(query.fields))
            state = "WARN" if missing or undeclared else "OK  "
            print(f"{state} {query.id} {mode}: totalRows={res.total_rows} missingFields={missing} undeclaredFields={undeclared}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
