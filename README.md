# nexthink-mcp

A **read-only** [MCP](https://modelcontextprotocol.io) server that lets an AI agent read **Nexthink** data through the
NQL API. It uses the official `mcp` SDK (FastMCP). It supports stdio and Streamable HTTP with bearer-token auth.

There are **no write tools and no Remote Actions**. The server only runs **saved NQL queries** that are listed in its
catalog ([`src/nexthink_mcp/saved_queries.json`](src/nexthink_mcp/saved_queries.json)).

**Compatibility:** this interface replaces the earlier device, application, and experience tools with saved-query tools.
The `run_saved_query` response shape also changed. Existing clients must be updated.

## Start here

Cloning the repo gives you the whole server. Two things are specific to you and are **not** in the repo: your Nexthink
credentials, and the saved queries that live in your Nexthink tenant. Pick the path that fits:

| I want to... | Go to |
|---|---|
| See it work first, with no Nexthink tenant | [Try it with the simulator](#try-it-with-the-simulator) |
| Connect it to my Nexthink tenant | [Connect to your Nexthink tenant](#connect-to-your-nexthink-tenant) |
| Use it from Claude or another MCP client | [Connect an AI client](#connect-an-ai-client) |
| Deploy it (Docker, OpenShift, Azure) | [Deployment](#deployment) |

## Why a catalog

Nexthink's NQL API runs saved queries by ID only. Raw NQL text is rejected, and there is no API that lists saved
queries. The catalog does two jobs:

- **Context for the agent:** each entry says what the query returns, which parameters it takes and which fields come back.
- **Allowlist:** the API credential can run any saved query in the tenant. This server runs only catalog IDs and checks
  parameters before it calls Nexthink.

That is why the bundled catalog is only a placeholder: the real queries live in each customer's Nexthink tenant, so each
customer lists their own. [`examples/simulator_catalog.json`](examples/simulator_catalog.json) is a complete worked
example you can copy from.

## Requirements

- **Python 3.10 or newer.** macOS ships Python 3.9, which is too old; install a newer one (for example
  `brew install python@3.13`) and use it for the commands below.
- **Git** to clone the repo.
- If your organisation requires a private package index, configure `pip` for it before installing.
- For a real tenant: a Nexthink **API credential** (client ID and secret) and the **saved queries** enabled for the API.
  A Nexthink admin creates both. See [Connect to your Nexthink tenant](#connect-to-your-nexthink-tenant).

## Install

```bash
git clone https://github.com/rajeev-ciroos/nexthink-mcp.git
cd nexthink-mcp
python3.13 -m venv .venv          # any Python 3.10+
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest        # optional: the unit tests need no Nexthink and no network
```

`mcp` is pinned below 2 because 2.x renamed `FastMCP`.

## Try it with the simulator

[`nexthink-simulator`](https://github.com/rajeev-ciroos/nexthink-simulator) is a fake Nexthink API with seeded data and
four injectable incident scenarios. It lets you run and test this server without a tenant.

```bash
# 1. In a folder next to this repo, start the simulator (Terminal 1)
git clone https://github.com/rajeev-ciroos/nexthink-simulator.git
cd nexthink-simulator
python3.13 -m venv .venv && .venv/bin/pip install -e .
SIM_CLIENT_ID=sim-client SIM_CLIENT_SECRET=change-me SCENARIO=app_rollout_crashes \
  .venv/bin/nexthink-simulator --port 8080

# 2. In this repo (Terminal 2), point the server at it and use the example catalog
cd ../nexthink-mcp
export NEXTHINK_BASE_URL=http://127.0.0.1:8080
export NEXTHINK_CLIENT_ID=sim-client
export NEXTHINK_CLIENT_SECRET=change-me
export NEXTHINK_QUERY_CATALOG="$PWD/examples/simulator_catalog.json"
export NEXTHINK_MCP_AUTH_TOKEN="$(openssl rand -hex 32)"

# 3. Check that the catalog queries work, then talk to the server like a real client
.venv/bin/python scripts/validate_catalog.py
.venv/bin/python scripts/smoke_client.py stdio
```

You should see `check_connection: ok` and the five example queries listed. To use it from an AI client, see
[Connect an AI client](#connect-an-ai-client). Ask the agent which application is crashing: the `app_rollout_crashes`
scenario is built so that Zoom Workplace 6.2.0 crashes on Windows, and `http://127.0.0.1:8080/_sim/state` shows the
ground truth.

**Simulator limits:** it supports `run_saved_query`, but **not** `export_saved_query`. The server only downloads export
results from an `https` URL, and the simulator serves plain `http`. The example catalog also leaves out the large
device-boots query because it can only be fetched by export. The other simulator scenarios are `healthy_baseline`,
`site_wifi_degradation` and `windows_update_slow_boot` (set `SCENARIO`).

**With Docker instead** (needs both repos side by side, and Docker running):

```bash
cp .env.simulator.example .env
echo "NEXTHINK_MCP_AUTH_TOKEN=$(openssl rand -hex 32)" >> .env
docker compose up --build        # simulator on :8080, MCP server on :8000
```

The compose path has not been tested in a Docker environment; the local Python steps above have.

## Connect to your Nexthink tenant

1. **Create an API credential.** In Nexthink, a Nexthink admin creates an API client (a client ID and secret) that is
   allowed to use the NQL API. Keep the secret in your approved secret storage.
2. **Create the saved queries** you want the agent to use and enable them for API use. See
   [Adding a saved query](#adding-a-saved-query). The ID of each query looks like `#my_query_name`.
3. **Set the configuration** (see the table below). At minimum: `NEXTHINK_BASE_URL`, `NEXTHINK_CLIENT_ID`,
   `NEXTHINK_CLIENT_SECRET`, and for HTTP a token from `openssl rand -hex 32`. `.env.example` lists all settings.
4. **Fill in the catalog.** Replace the placeholder in `src/nexthink_mcp/saved_queries.json`, or keep your own file
   elsewhere and point `NEXTHINK_QUERY_CATALOG` at it. Use [`examples/simulator_catalog.json`](examples/simulator_catalog.json)
   as a model.
5. **Validate it against your tenant:**
   ```bash
   .venv/bin/python scripts/validate_catalog.py --export
   ```
   It runs every catalog query with its example parameters and compares the fields. It prints statuses, counts and field
   names, never row values. Fix any `FAIL` or `WARN` before going on.
6. **Smoke-test the server:** `.venv/bin/python scripts/smoke_client.py stdio` should print `check_connection: ok`.
7. **Connect an AI client** ([next section](#connect-an-ai-client)).

## Connect an AI client

**Claude Code, over stdio** (the server runs as a child process):

```bash
claude mcp add nexthink \
  -e NEXTHINK_BASE_URL=... -e NEXTHINK_CLIENT_ID=... -e NEXTHINK_CLIENT_SECRET=... \
  -e NEXTHINK_QUERY_CATALOG=/absolute/path/to/saved_queries.json \
  -- /absolute/path/to/nexthink-mcp/.venv/bin/nexthink-mcp
```

**Claude Desktop, over stdio:** add this to `claude_desktop_config.json`, using absolute paths:

```json
{
  "mcpServers": {
    "nexthink": {
      "command": "/absolute/path/to/nexthink-mcp/.venv/bin/nexthink-mcp",
      "env": {
        "NEXTHINK_BASE_URL": "https://<instance>.api.<region>.nexthink.cloud",
        "NEXTHINK_CLIENT_ID": "...",
        "NEXTHINK_CLIENT_SECRET": "...",
        "NEXTHINK_QUERY_CATALOG": "/absolute/path/to/saved_queries.json"
      }
    }
  }
}
```

**Over HTTP** (a shared or remote server): start it with `nexthink-mcp --transport http --host 127.0.0.1 --port 8000`
(see [Run](#run)), then point the client at `http://127.0.0.1:8000/mcp` with the header
`Authorization: Bearer <NEXTHINK_MCP_AUTH_TOKEN>`. For example, in Claude Code:

```bash
claude mcp add --transport http nexthink http://127.0.0.1:8000/mcp \
  --header "Authorization: Bearer $NEXTHINK_MCP_AUTH_TOKEN"
```

Clients must refresh their MCP connection after you change the catalog.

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

- **Dropped:** any `user.*` field, including prefixed ones such as `last_logged_on_user.name`; any field that names a
  person (user name, UPN, email, full name, SID), including NQL aliases such as `user_name` or `last_login_user_name`;
  and a device's public IP address.
- **Kept:** device names, sites, locations, destination (server) IPs and counts such as the number of users with errors.
- **Never returned:** the NQL text Nexthink sends back (`executedQuery`), because a saved query can hard-code names.

This filter does not catch all personal or sensitive data. It matches field names, so an unusual alias can get through.
Device names, locations, and destination IPs can also be sensitive. Review each query and its outputs before sharing
access. The catalog loader refuses entries that declare a field the filter drops.

## Configuration (environment variables only)

| Variable | Required | Purpose |
|---|---|---|
| `NEXTHINK_BASE_URL` | yes | API base URL, e.g. `https://<instance>.api.<region>.nexthink.cloud` |
| `NEXTHINK_CLIENT_ID` | yes | API credential (client id) |
| `NEXTHINK_CLIENT_SECRET` | yes | API credential sent to `NEXTHINK_BASE_URL` as HTTP Basic |
| `NEXTHINK_MCP_AUTH_TOKEN` | for HTTP | Bearer token clients must send. **HTTP refuses to start without it.** Generate with `openssl rand -hex 32` |
| `NEXTHINK_QUERY_CATALOG` | no | Path to a catalog JSON file. Default: the bundled `saved_queries.json` |

`.env.example` lists the settings without credentials. The server reads the environment; it does not load `.env` itself
(docker compose does). Use your approved secret manager for all secrets. Timeouts, retries and row limits are constants
at the top of `client.py`. The server refuses to start if the catalog is missing or invalid.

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
   known personal-data fields out of `fields`, and leave them out of the saved query itself where you can; the filter is
   limited to known names (see [Personal data](#personal-data)). A complete example is in
   [`examples/simulator_catalog.json`](examples/simulator_catalog.json).
3. Check it against the tenant. The script runs every catalog query with its example parameters and compares fields; it
   prints statuses, counts and field names, never row values:

   ```bash
   .venv/bin/python scripts/validate_catalog.py --export
   ```

4. Deploy the catalog with the server. Clients must refresh their MCP connection to see new descriptions.

## Run

```bash
# stdio (Claude Desktop, MCP Inspector)
.venv/bin/nexthink-mcp

# Streamable HTTP on loopback (health check: /healthz, no auth)
.venv/bin/nexthink-mcp --transport http --host 127.0.0.1 --port 8000

# talk to it like a real client
.venv/bin/python scripts/smoke_client.py stdio
.venv/bin/python scripts/smoke_client.py http http://127.0.0.1:8000/mcp
```

Set the bearer token in the environment using approved secret storage; the smoke client reads it there, not from its
arguments. For remote use, provide TLS and appropriate network controls before exposing the service.

## Deployment

All deployments need the same inputs: the [configuration](#configuration-environment-variables-only) above and your
catalog. The container image bundles `src/nexthink_mcp/saved_queries.json`, so either edit that file before you build,
or mount your own file and set `NEXTHINK_QUERY_CATALOG` to its path (for example from a ConfigMap).

### Docker

```bash
docker build -t nexthink-mcp .
docker run --rm -p 127.0.0.1:8000:8000 \
  -e NEXTHINK_BASE_URL=... -e NEXTHINK_CLIENT_ID=... -e NEXTHINK_CLIENT_SECRET=... \
  -e NEXTHINK_MCP_AUTH_TOKEN=... nexthink-mcp
```

The image has not been built in the environment this was written in. `BASE_IMAGE` can be swapped for an approved base image.

### OpenShift

Manifests are in `openshift/`. Use approved private sources for images and packages. Use your approved secret manager
for `nexthink-mcp`. Set up TLS and network restrictions before deployment. The manifests have not been verified on
a real OpenShift cluster.

### Azure App Service

The minimal entry point in `azure/app_entry.py` starts the HTTP transport and disables its separate GET event stream.
Provide deployment configuration, TLS, network restrictions, and secret access through your approved process.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `check_connection` says `not_configured` | `NEXTHINK_BASE_URL`, `NEXTHINK_CLIENT_ID` or `NEXTHINK_CLIENT_SECRET` is missing from the environment the server runs in. Clients that start the server (Claude Desktop, Claude Code) must pass them in `env` |
| Server won't start, mentions the catalog | The catalog file is missing or invalid, or declares a field the privacy filter drops. The error names the entry |
| `404 ... no saved query` | The query ID is not created or not enabled for the API in that tenant, or `NEXTHINK_BASE_URL` is wrong |
| `400` on a query with parameters | Parameter names in the catalog differ from the ones in the saved query, or a value contains a forbidden character |
| `401` | Wrong client ID or secret, or the bearer token on an HTTP client does not match `NEXTHINK_MCP_AUTH_TOKEN` |
| HTTP server refuses to start | `NEXTHINK_MCP_AUTH_TOKEN` is not set |
| `RESULT_TOO_LARGE` or `nexthinkRowLimitReached` | The result is over 1,000 rows. Use `export_saved_query` |
| `EXPORT_BAD_URL` | The export result URL is not `https`. Expected with the simulator, which cannot do exports |
| `pip install` fails with a Python version error | Python is older than 3.10. Install a newer one and recreate `.venv` |
| New or changed queries do not show up in the client | Restart the server and refresh the client's MCP connection |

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

## License

MIT. See [LICENSE](LICENSE).
