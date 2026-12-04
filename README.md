# nexthink-mcp

A **read-only** [MCP](https://modelcontextprotocol.io) server lets an AI agent read **Nexthink** data through the NQL
API. It uses the official `mcp` SDK (FastMCP). It supports stdio and Streamable HTTP with bearer-token auth.

There are **no write tools and no Remote Actions**. The server only runs **saved NQL queries** that are listed in its
catalog ([`src/nexthink_mcp/saved_queries.json`](src/nexthink_mcp/saved_queries.json)).

> **Before use:** the bundled catalog contains a placeholder, not a real query. Replace it with approved saved queries
> from your own tenant. See [Adding a saved query](#adding-a-saved-query).

**Compatibility:** this interface replaces the earlier device, application, and experience tools with saved-query tools.
The `run_saved_query` response shape also changed. Existing clients must be updated.

## Why a catalog

Nexthink's NQL API runs **saved queries by ID** only. Raw NQL text is rejected, and there is no API that lists saved
queries. The catalog does two jobs:

- **Context for the agent:** each entry says what the query returns, which parameters it takes and which fields come back.
- **Allowlist:** the API credential can run any saved query in the tenant. This server runs only catalog IDs and checks
  parameters before it calls Nexthink.

## Tools

| Tool | Use it for |
|---|---|
| `check_connection` | Verify config, token, and NQL API access by running the catalog's health-check query (1 row) |
| `list_saved_queries` | The allowed queries: `queryId`, description, parameters (with examples) and fields |
| `run_saved_query` | Run one catalog query with its parameters; up to 1,000 rows |
| `export_saved_query` | Run one catalog query through the async export for bigger results; up to 10,000 rows, values as strings |

### Data latency and limits

Every tool description says this too, so the agent sees it:

- **Latency:** data may be several minutes behind; the newest ~15 minutes of events may be missing. These timings are
  assumptions and should be checked for your tenant. All times are UTC.
- **Limits** (each result reports `truncated`; check it):
  - `run_saved_query`: `max_rows` default 100, max 1,000. Nexthink's synchronous execute returns at most 1,000 rows;
    `nexthinkRowLimitReached` is true when it hit that cap, so use `export_saved_query` instead.
  - `export_saved_query`: `max_rows` default 1,000, max 10,000. Polls every 2 s and gives up after 120 s; refuses results
    files over 50 MB. `totalRows` is the full count in the file.
- **Parameters:** exactly the ones the query declares, as strings of 1-200 characters, without quotes, backslashes, pipes,
  backticks or control characters. Bad input is rejected before any call to Nexthink.

### Personal data

The server filters known identity columns by field name when it parses a Nexthink response
([`pii.py`](src/nexthink_mcp/pii.py)). This applies to both execute and export results.

- **Dropped:** any `user.*` field; any field that names a person (user name, UPN, email, full name, SID), including NQL
  aliases such as `user_name` or `last_login_user_name`; and a device's public IP address.
- **Kept:** device names, sites, locations, destination (server) IPs and counts such as the number of users with errors.
- **Never returned:** the NQL text Nexthink sends back (`executedQuery`), because a saved query can hard-code names.

This filter does not catch all personal or sensitive data. It matches field names, so an unusual alias can get through.
Device names, locations, and destination IPs can also be sensitive. Review each query and its outputs before sharing
access. The catalog loader refuses entries that declare a field the filter drops.

## Setup

Python 3.10+. Set up an approved private package source first. `mcp` is pinned below 2 because 2.x renamed `FastMCP`.

```bash
python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
```

### Configuration (environment variables only)

| Variable | Required | Purpose |
|---|---|---|
| `NEXTHINK_BASE_URL` | yes | API base URL, e.g. `https://<instance>.api.<region>.nexthink.cloud` |
| `NEXTHINK_CLIENT_ID` | yes | API credential (client id) |
| `NEXTHINK_CLIENT_SECRET` | yes | API credential sent to `NEXTHINK_BASE_URL` as HTTP Basic |
| `NEXTHINK_MCP_AUTH_TOKEN` | for HTTP | Bearer token clients must send. **HTTP refuses to start without it** |
| `NEXTHINK_QUERY_CATALOG` | no | Path to a catalog JSON file. Default: the bundled `saved_queries.json` |

`.env.example` lists the settings without credentials. Use your approved secret manager for all secrets. Timeouts,
retries and row limits are constants at the top of `client.py`. The server refuses to start if the catalog is missing
or invalid.

### Network egress

The server calls `NEXTHINK_BASE_URL`. `export_saved_query` also downloads the results file from a pre-signed **AWS S3**
URL, without the Nexthink token. Limit outbound access to the approved API and export endpoints.

## Adding a saved query

1. A Nexthink admin creates the query under **Administration > NQL API queries** and enables it for API use. Parameters are
   `$name` placeholders, allowed only in `where` clauses.
2. Replace the placeholder in `saved_queries.json`, or point `NEXTHINK_QUERY_CATALOG` at your own file. Set
   `healthCheckQueryId` to an approved query with no parameters. Add entries with the same `queryId` and parameter names:

   ```json
   {
     "queryId": "#crashes_for_app",
     "name": "Crashes for one application",
     "description": "What it returns, the time window it covers, and when to use it.",
     "parameters": [{"name": "app", "description": "Exact application name", "example": "Example App"}],
     "fields": ["application.name", "total_number_of_crashes"]
   }
   ```

   The description is all the agent knows about the query, so say what it returns and over what time window. Leave
   known personal-data fields out of `fields`; the filter is limited to known names (see [Personal data](#personal-data)).
3. Check it against the tenant. The script runs every catalog query with its example parameters and compares fields; it
   prints statuses, counts and field names, never row values:

   ```bash
   python scripts/validate_catalog.py --export
   ```

4. Deploy the catalog with the server. Clients must refresh their MCP connection to see new descriptions.

### Run

```bash
# stdio (Claude Desktop, MCP Inspector)
.venv/bin/nexthink-mcp

# Streamable HTTP on loopback (health check: /healthz, no auth)
.venv/bin/nexthink-mcp --transport http --host 127.0.0.1 --port 8000

# talk to it like a real client
.venv/bin/python scripts/smoke_client.py http http://127.0.0.1:8000/mcp
```

Set the bearer token in the environment using approved secret storage; the smoke client reads it there, not from its
arguments. For remote use, provide TLS and appropriate network controls before exposing the service.

### OpenShift

Manifests are in `openshift/`. Use approved private sources for images and packages. Use your approved secret manager
for `nexthink-mcp`. Set up TLS and network restrictions before deployment. The manifests have not been verified on
a real OpenShift cluster.

### Azure App Service

The minimal entry point in `azure/app_entry.py` starts the HTTP transport and disables its separate GET event stream.
Provide deployment configuration, TLS, network restrictions, and secret access through your approved process.

### With the simulator (docker compose)

The sibling simulator implements an older API and may not support the saved-query tools. The unit tests use
`tests/fakes.py` and do not need a live tenant.

## How it talks to Nexthink

`src/nexthink_mcp/client.py` is the only module that knows paths, payloads, auth and row limits. Its API flows are:

- **Token:** `POST {base}/api/v1/token`, client id and secret as HTTP Basic, form `grant_type=client_credentials`, no
  scope. Cached until a minute before `expires_in`, refreshed once on a 401.
- **Execute:** `POST {base}/api/v2/nql/execute` with `{"queryId", "parameters"?}`. The response has `data` (a list of
  row objects), `executedQuery`, `executionDateTime` and `rows`. An unknown ID returns 404; wrong parameters return 400
  with the detail in `_embedded.errors`, which the client passes on.
- **Export:** `POST {base}/api/v1/nql/export` with the same body returns `{"exportId"}`. `GET
  {base}/api/v1/nql/status/{exportId}` moves to `COMPLETED` with a `resultsFileUrl`, or `ERROR`. The results file is a
  UTF-8 CSV on a pre-signed S3 URL. It is fetched with no token, no redirects and https only.
- 429, 502, 503 and 504 are retried up to 3 times, honouring `Retry-After`.

**Still unverified:** whether Nexthink substitutes parameter values safely (the catalog rejects risky characters anyway),
the name of the pending export status (the client accepts `SUBMITTED` and `IN_PROGRESS`), and the real row and export
limits for your tenant.

## Not covered

Raw NQL, Remote Actions, campaigns, alerts and any write. New data means a new saved query and catalog entry, not code.
