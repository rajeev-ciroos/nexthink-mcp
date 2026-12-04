"""A scripted fake Nexthink behind httpx.MockTransport: records requests, answers saved queries by queryId."""
from __future__ import annotations

import asyncio
import json

import httpx

from nexthink_mcp.catalog import parse_catalog
from nexthink_mcp.client import NexthinkClient
from nexthink_mcp.config import Settings
from nexthink_mcp.server import build_server
from nexthink_mcp.tools.context import AppContext

SETTINGS = Settings(base_url="https://nx.test", client_id="client-1", client_secret="s3cr3t-value", mcp_auth_token="tok")
RESULTS_URL = "https://files.test/results/abc?sig=xyz"

CATALOG = parse_catalog({
    "healthCheckQueryId": "#health",
    "queries": [
        {"queryId": "#health", "name": "Health", "description": "One row.", "fields": ["n"]},
        {
            "queryId": "#crashes_by_app", "name": "Crashes", "description": "Crashes for one app.",
            "parameters": [{"name": "app", "description": "Application name", "example": "Zoom"}],
            "fields": ["application.name", "crashes"],
        },
    ],
})


class FakeNexthink:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.rows: dict[str, list[dict]] = {"#health": [{"n": 1}]}
        self.csv = "n\r\n1\r\n"
        self.token_calls = 0
        self.status_script: list[dict] = [{"status": "SUBMITTED"}, {"status": "IN_PROGRESS"}, {"status": "COMPLETED", "resultsFileUrl": RESULTS_URL}]
        self.fail_next: list[int] = []  # statuses to answer with before behaving
        self.revoke_token_once = False

    def bodies(self, path: str) -> list[dict]:
        return [json.loads(r.content) for r in self.requests if r.url.path == path]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        path = req.url.path
        if path == "/api/v1/token":
            self.token_calls += 1
            return httpx.Response(200, json={"access_token": f"tok-{self.token_calls}", "token_type": "Bearer", "expires_in": 3600})
        if req.url.host == "files.test":
            return httpx.Response(200, content=self.csv.encode("utf-8-sig"), headers={"Content-Type": "binary/octet-stream"})
        if self.fail_next:
            return httpx.Response(self.fail_next.pop(0), headers={"Retry-After": "0"}, json={"code": "BUSY", "message": "busy"})
        if self.revoke_token_once and req.headers["authorization"] == "Bearer tok-1":
            self.revoke_token_once = False
            return httpx.Response(401, json={"code": "UNAUTHORIZED", "message": "expired"})
        if path in ("/api/v2/nql/execute", "/api/v1/nql/export"):
            body = json.loads(req.content)
            if not body.get("queryId"):
                return httpx.Response(400, json={"message": "Bad Request", "_embedded": {"errors": [{"message": "request.queryId: must not be blank"}]}})
            if body["queryId"] not in self.rows:
                return httpx.Response(404, json={"code": 100, "message": f"No document found with the ID {body['queryId']}"})
            if path.endswith("/export"):
                return httpx.Response(200, json={"exportId": "abc"})
            rows = self.rows[body["queryId"]]
            return httpx.Response(200, json={"queryId": body["queryId"], "executedQuery": "devices | list n", "rows": len(rows),
                                             "data": rows, "executionDateTime": "2026-11-17T12:00:00"})
        if path == "/api/v1/nql/status/abc":
            step = self.status_script.pop(0) if len(self.status_script) > 1 else self.status_script[0]
            return httpx.Response(200, json=step)
        return httpx.Response(404, json={"code": "NOT_FOUND", "message": path})


async def _instant(_):
    return None


def make(fake: FakeNexthink, settings: Settings = SETTINGS, **client_kw):
    client = NexthinkClient(settings, transport=httpx.MockTransport(fake), sleep=_instant, poll_interval_s=0, **client_kw)
    return build_server(settings, ctx=AppContext(settings, client, CATALOG)), client


async def call(mcp, name, args=None):
    content = await mcp.call_tool(name, args or {})
    if isinstance(content, tuple):  # (content, structured) in newer SDKs
        content = content[0]
    return json.loads(content[0].text)


def run(coro):
    return asyncio.run(coro)
