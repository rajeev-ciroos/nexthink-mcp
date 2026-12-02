"""The ONLY module that knows how Nexthink's API looks: URL paths, auth, request/response payloads and row limits.

Nexthink runs saved queries by ID; the client uses the execute API or the export flow with a CSV results file.
"""
from __future__ import annotations

import asyncio
import csv
import io
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlparse

import httpx

from .config import Settings
from .errors import NexthinkError
from .pii import drop_pii

TOKEN_PATH = "/api/v1/token"  # client credentials as HTTP Basic, form grant_type=client_credentials, no scope
EXECUTE_PATH = "/api/v2/nql/execute"  # POST {"queryId","parameters"} -> {"queryId","executedQuery","rows","data":[{...}],"executionDateTime"}
EXPORT_PATH = "/api/v1/nql/export"  # POST {"queryId","parameters"} -> {"exportId"}
STATUS_PATH = "/api/v1/nql/status/{export_id}"  # GET -> {"status","resultsFileUrl"|"errorDescription"}
STATUS_PENDING = ("SUBMITTED", "IN_PROGRESS")
STATUS_DONE, STATUS_FAILED = "COMPLETED", "ERROR"

EXECUTE_ROW_LIMIT = 1000  # Nexthink's synchronous execute returns at most this many rows
EXPORT_MAX_BYTES = 50 * 1024 * 1024  # refuse to download bigger results files
POLL_INTERVAL_S = 2.0
EXPORT_TIMEOUT_S = 120.0
REQUEST_TIMEOUT_S = 30.0
MAX_RETRIES = 3
MAX_RETRY_SLEEP_S = 30.0
RETRY_STATUSES = {429, 502, 503, 504}
MAX_ERROR_LEN = 500


def _error_from_response(resp: httpx.Response) -> NexthinkError:
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    code = body.get("code") or body.get("error") or "unknown"
    message = str(body.get("message") or body.get("error_description") or resp.reason_phrase or "request failed").splitlines()[0]
    # Validation errors carry the useful detail here; the top-level message is just "Bad Request".
    embedded = body.get("_embedded") if isinstance(body.get("_embedded"), dict) else {}
    details = [str(e["message"]) for e in embedded.get("errors") or [] if isinstance(e, dict) and e.get("message")]
    if details:
        message = f"{message}: {'; '.join(details)}"
    return NexthinkError(resp.status_code, str(code), message[:MAX_ERROR_LEN])


@dataclass
class QueryResult:
    query_id: str
    rows: list[dict]
    truncated: bool
    total_rows: int
    executed_query: str | None
    executed_at: str | None


class NexthinkClient:
    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        poll_interval_s: float = POLL_INTERVAL_S,
        export_timeout_s: float = EXPORT_TIMEOUT_S,
    ):
        self.settings = settings
        self._transport = transport
        self._sleep = sleep
        self._poll = poll_interval_s
        self._export_timeout = export_timeout_s
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    # ---- transport -------------------------------------------------------------------------------------------------
    def _http(self) -> httpx.AsyncClient:
        self.settings.require()
        return httpx.AsyncClient(transport=self._transport, timeout=REQUEST_TIMEOUT_S, follow_redirects=False)

    async def _get_token(self, http: httpx.AsyncClient) -> str:
        async with self._lock:
            if self._token and time.monotonic() < self._expires_at - 60:
                return self._token
            resp = await self._request(
                http, "POST", self.settings.base_url + TOKEN_PATH, data={"grant_type": "client_credentials"},
                auth=(self.settings.client_id, self.settings.client_secret), bearer=False,
            )
            body = resp.json()
            self._token = body["access_token"]
            self._expires_at = time.monotonic() + float(body.get("expires_in", 900))
            return self._token

    async def _request(
        self, http: httpx.AsyncClient, method: str, url: str, *, json: Any = None, data: Any = None,
        auth: tuple[str, str] | None = None, bearer: bool = True,
    ) -> httpx.Response:
        attempt, refreshed = 0, False
        while True:
            headers = {"Accept": "application/json"}
            if bearer:
                headers["Authorization"] = f"Bearer {await self._get_token(http)}"
            resp = await http.request(method, url, json=json, data=data, auth=auth, headers=headers)
            if resp.status_code == 401 and bearer and not refreshed:
                self._token, refreshed = None, True
                continue
            if resp.status_code in RETRY_STATUSES and attempt < MAX_RETRIES:
                try:
                    delay = float(resp.headers["Retry-After"])
                except (KeyError, ValueError):
                    delay = float(2**attempt)
                await self._sleep(min(delay, MAX_RETRY_SLEEP_S))
                attempt += 1
                continue
            if resp.status_code >= 400:
                raise _error_from_response(resp)
            return resp

    @staticmethod
    def _body(query_id: str, parameters: dict[str, str] | None) -> dict:
        return {"queryId": query_id, **({"parameters": parameters} if parameters else {})}

    # ---- saved queries ---------------------------------------------------------------------------------------------
    async def execute(self, query_id: str, parameters: dict[str, str] | None, max_rows: int) -> QueryResult:
        """Run a saved query synchronously. Nexthink returns at most EXECUTE_ROW_LIMIT rows."""
        if not 1 <= max_rows <= EXECUTE_ROW_LIMIT:
            raise ValueError(f"max_rows must be between 1 and {EXECUTE_ROW_LIMIT}")
        async with self._http() as http:
            body = (await self._request(
                http, "POST", self.settings.base_url + EXECUTE_PATH, json=self._body(query_id, parameters))).json()
        rows = body.get("data") or []
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise NexthinkError(502, "UNEXPECTED_RESPONSE", "execute response 'data' was not a list of rows")
        rows = drop_pii(rows)
        return QueryResult(query_id, rows[:max_rows], len(rows) > max_rows, len(rows), body.get("executedQuery"),
                           body.get("executionDateTime"))

    async def export(self, query_id: str, parameters: dict[str, str] | None, max_rows: int) -> QueryResult:
        """Run a saved query through the async export flow and parse its CSV results file. Values are strings."""
        if max_rows < 1:
            raise ValueError("max_rows must be at least 1")
        async with self._http() as http:
            exported = (await self._request(
                http, "POST", self.settings.base_url + EXPORT_PATH, json=self._body(query_id, parameters))).json()
            export_id = exported.get("exportId")
            if not export_id:
                raise NexthinkError(502, "EXPORT_NO_ID", "export response had no exportId")
            path = STATUS_PATH.format(export_id=quote(str(export_id), safe=""))
            deadline = time.monotonic() + self._export_timeout
            while True:
                status = (await self._request(http, "GET", self.settings.base_url + path)).json()
                state = status.get("status")
                if state == STATUS_DONE:
                    break
                if state == STATUS_FAILED:
                    raise NexthinkError(502, "EXPORT_FAILED", str(status.get("errorDescription") or "export failed")[:MAX_ERROR_LEN])
                if state not in STATUS_PENDING:
                    raise NexthinkError(502, "EXPORT_UNEXPECTED_STATUS", f"unexpected export status {state!r}")
                if time.monotonic() >= deadline:
                    raise NexthinkError(504, "EXPORT_TIMEOUT", f"export not finished after {self._export_timeout:.0f}s")
                await self._sleep(self._poll)
            text = await self._download(http, status.get("resultsFileUrl") or "")
        rows = drop_pii(list(csv.DictReader(io.StringIO(text))))
        return QueryResult(query_id, rows[:max_rows], len(rows) > max_rows, len(rows), None, None)

    async def _download(self, http: httpx.AsyncClient, url: str) -> str:
        # The results file is a pre-signed URL on another host (AWS S3): no bearer token, no redirects, https only.
        if urlparse(url).scheme != "https" or not urlparse(url).netloc:
            raise NexthinkError(502, "EXPORT_BAD_URL", "export finished without a usable https resultsFileUrl")
        chunks, size = [], 0
        async with http.stream("GET", url) as resp:
            if resp.status_code >= 400:
                raise NexthinkError(502, "EXPORT_DOWNLOAD_FAILED", f"results file download returned HTTP {resp.status_code}")
            async for chunk in resp.aiter_bytes():
                size += len(chunk)
                if size > EXPORT_MAX_BYTES:
                    raise NexthinkError(502, "EXPORT_TOO_LARGE", f"results file is larger than {EXPORT_MAX_BYTES // (1024 * 1024)} MB")
                chunks.append(chunk)
        return b"".join(chunks).decode("utf-8-sig")

    async def check(self, query_id: str) -> dict:
        res = await self.execute(query_id, None, 1)
        return {"queryOk": True, "healthCheckQueryId": query_id, "executedAt": res.executed_at}
