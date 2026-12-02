import asyncio
import json
import runpy
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from nexthink_mcp.config import Settings
from nexthink_mcp.server import main
from tests.fakes import FakeNexthink, make


def test_http_requires_bearer_token_but_healthz_is_open():
    mcp, _ = make(FakeNexthink())
    from nexthink_mcp.server import BearerAuth

    app = mcp.streamable_http_app()
    app.add_middleware(BearerAuth, token="tok")
    with TestClient(app) as c:
        assert c.get("/healthz").text == "ok"
        assert c.post("/mcp", json={}).status_code == 401
        assert c.post("/mcp", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401
        r = c.post("/mcp", json={}, headers={"Authorization": "Bearer tok", "Accept": "application/json, text/event-stream"})
        assert r.status_code != 401


def test_settings_from_env_only(monkeypatch):
    for k in ("NEXTHINK_BASE_URL", "NEXTHINK_CLIENT_ID", "NEXTHINK_CLIENT_SECRET", "NEXTHINK_MCP_AUTH_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    assert len(Settings.from_env().missing) == 3
    monkeypatch.setenv("NEXTHINK_BASE_URL", "https://nx.test/")
    monkeypatch.setenv("NEXTHINK_CLIENT_ID", "a")
    monkeypatch.setenv("NEXTHINK_CLIENT_SECRET", "b")
    s = Settings.from_env()
    assert s.base_url == "https://nx.test" and not s.missing and "hunter2" not in repr(s)


def test_http_transport_refuses_to_start_without_a_token(monkeypatch):
    monkeypatch.delenv("NEXTHINK_MCP_AUTH_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["nexthink-mcp", "--transport", "http"])
    with pytest.raises(SystemExit, match="NEXTHINK_MCP_AUTH_TOKEN"):
        main()


def test_http_transport_refuses_an_unresolved_key_vault_reference_as_token(monkeypatch):
    monkeypatch.setenv("NEXTHINK_MCP_AUTH_TOKEN", "@Microsoft.KeyVault(VaultName=kv;SecretName=NEXTHINK-MCP-AUTH-TOKEN)")
    monkeypatch.setattr("sys.argv", ["nexthink-mcp", "--transport", "http"])
    with pytest.raises(SystemExit, match="unresolved Key Vault reference"):
        main()


def test_disable_get_stream_requires_http_transport(monkeypatch):
    monkeypatch.setattr("sys.argv", ["nexthink-mcp", "--disable-get-stream"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


def test_azure_entry_point_enables_get_stream_workaround(monkeypatch):
    args = []
    monkeypatch.setenv("PORT", "8765")
    monkeypatch.setattr("nexthink_mcp.server.main", lambda: args.extend(sys.argv))
    monkeypatch.setattr("sys.argv", ["app_entry.py"])
    monkeypatch.setattr("sys.path", sys.path.copy())
    runpy.run_path(str(Path(__file__).resolve().parents[1] / "azure" / "app_entry.py"))
    assert "--disable-get-stream" in args
    assert args[args.index("--port") + 1] == "8765"


def test_smoke_client_http_reads_token_from_environment(monkeypatch):
    module = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "smoke_client.py"))
    seen = {}

    @asynccontextmanager
    async def stream(url, headers):
        seen.update(url=url, headers=headers)
        yield object(), object(), None

    class Session:
        def __init__(self, *_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

    async def run(_):
        pass

    namespace = module["main"].__globals__
    monkeypatch.setitem(namespace, "streamablehttp_client", stream)
    monkeypatch.setitem(namespace, "ClientSession", Session)
    monkeypatch.setitem(namespace, "run", run)
    monkeypatch.setenv("NEXTHINK_MCP_AUTH_TOKEN", "fake-token")
    monkeypatch.setattr("sys.argv", ["smoke_client.py", "http", "https://example.test/mcp"])
    asyncio.run(module["main"]())
    assert seen == {"url": "https://example.test/mcp", "headers": {"Authorization": "Bearer fake-token"}}


def test_smoke_client_http_requires_token(monkeypatch):
    module = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "smoke_client.py"))
    monkeypatch.delenv("NEXTHINK_MCP_AUTH_TOKEN", raising=False)
    monkeypatch.setattr("sys.argv", ["smoke_client.py", "http", "https://example.test/mcp"])
    with pytest.raises(SystemExit, match="NEXTHINK_MCP_AUTH_TOKEN"):
        asyncio.run(module["main"]())


@pytest.mark.parametrize(("disable_stream", "expected_get"), [(False, 400), (True, 405)])
def test_http_get_stream_option_preserves_auth_and_mcp_lifecycle(monkeypatch, disable_stream, expected_get):
    monkeypatch.setenv("NEXTHINK_MCP_AUTH_TOKEN", "test-token")
    args = ["nexthink-mcp", "--transport", "http", "--host", "0.0.0.0"]
    if disable_stream:
        args.append("--disable-get-stream")
    monkeypatch.setattr("sys.argv", args)
    apps = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: apps.append(app))
    main()

    headers = {"Authorization": "Bearer test-token", "Accept": "application/json, text/event-stream"}
    with TestClient(apps[0]) as client:
        assert client.get("/healthz").text == "ok"
        assert client.get("/mcp").status_code == 401
        assert client.get("/mcp", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/mcp", headers=headers).status_code == expected_get
        assert client.get("/unknown", headers=headers).status_code == 404

        response = client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "local-test", "version": "1"},
            },
        })
        assert response.status_code == 200
        session_headers = {**headers, "Mcp-Session-Id": response.headers["Mcp-Session-Id"]}
        assert client.post("/mcp", headers=session_headers, json={
            "jsonrpc": "2.0", "method": "notifications/initialized",
        }).status_code == 202
        if disable_stream:
            response = client.get("/mcp", headers=session_headers)
            assert response.status_code == 405
            assert response.headers["Allow"] == "POST, DELETE"
        response = client.post("/mcp", headers=session_headers, json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/list",
        })
        assert response.status_code == 200
        data = next(line[6:] for line in response.text.splitlines() if line.startswith("data: "))
        assert "check_connection" in {tool["name"] for tool in json.loads(data)["result"]["tools"]}
        assert client.delete("/mcp", headers=session_headers).status_code == 200
