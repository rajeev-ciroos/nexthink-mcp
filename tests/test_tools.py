import pytest
from mcp.server.fastmcp.exceptions import ToolError

from nexthink_mcp.config import Settings
from tests.fakes import FakeNexthink, call, make, run


def test_tool_list_is_read_only_and_documents_latency_and_limits():
    mcp, _ = make(FakeNexthink())
    tools = {t.name: t for t in run(mcp.list_tools())}
    assert set(tools) == {"check_connection", "list_saved_queries", "run_saved_query", "export_saved_query"}
    for name, t in tools.items():
        d = t.description.lower()
        assert "latency" in d, name
        assert "limit" in d or "max" in d, name
    assert "truncated" in tools["run_saved_query"].description


def test_check_connection_runs_health_query_and_never_leaks_secret():
    fake = FakeNexthink()
    out = run(call(make(fake)[0], "check_connection"))
    assert out["status"] == "ok" and out["healthCheckQueryId"] == "#health" and "s3cr3t" not in str(out)
    assert fake.bodies("/api/v2/nql/execute") == [{"queryId": "#health"}]


def test_check_connection_reports_not_configured_and_auth_errors():
    mcp, _ = make(FakeNexthink(), settings=Settings(base_url="https://nx.test"))
    out = run(call(mcp, "check_connection"))
    assert out["status"] == "not_configured" and out["missingConfiguration"] == ["NEXTHINK_CLIENT_ID", "NEXTHINK_CLIENT_SECRET"]
    fake = FakeNexthink()
    fake.fail_next = [403]
    out = run(call(make(fake)[0], "check_connection"))
    assert out["status"] == "error" and "403" in out["error"]


def test_list_saved_queries_describes_parameters_and_fields():
    out = run(call(make(FakeNexthink())[0], "list_saved_queries"))
    assert out["count"] == 2
    crashes = next(q for q in out["queries"] if q["queryId"] == "#crashes_by_app")
    assert crashes["parameters"] == [{"name": "app", "description": "Application name", "example": "Zoom"}]
    assert crashes["fields"] == ["application.name", "crashes"]


def test_run_saved_query_returns_rows_and_truncation():
    fake = FakeNexthink()
    fake.rows["#crashes_by_app"] = [{"application.name": "Zoom", "crashes": i} for i in range(4)]
    out = run(call(make(fake)[0], "run_saved_query", {"query_id": "#crashes_by_app", "parameters": {"app": "Zoom"}, "max_rows": 3}))
    assert out["truncated"] and out["rowCount"] == 3 and out["totalRows"] == 4 and out["maxRows"] == 3
    assert out["parameters"] == {"app": "Zoom"} and "executedQuery" not in out and not out["nexthinkRowLimitReached"]
    assert fake.bodies("/api/v2/nql/execute") == [{"queryId": "#crashes_by_app", "parameters": {"app": "Zoom"}}]


@pytest.mark.parametrize("args", [
    {"query_id": "#not_in_catalog"},
    {"query_id": "#crashes_by_app"},  # missing parameter
    {"query_id": "#crashes_by_app", "parameters": {"app": "Zoom", "extra": "x"}},
    {"query_id": "#crashes_by_app", "parameters": {"app": "Zoom' or 1=1"}},
    {"query_id": "#crashes_by_app", "parameters": {"app": "a | b"}},
    {"query_id": "#crashes_by_app", "parameters": {"app": "line\nbreak"}},
    {"query_id": "#crashes_by_app", "parameters": {"app": "x" * 201}},
    {"query_id": "#health", "max_rows": 1001},
    {"query_id": "#health", "max_rows": 0},
])
def test_run_saved_query_rejects_bad_input_without_calling_nexthink(args):
    fake = FakeNexthink()
    with pytest.raises(ToolError):
        run(call(make(fake)[0], "run_saved_query", args))
    assert fake.requests == []


def test_export_saved_query_returns_csv_rows_as_strings():
    fake = FakeNexthink()
    fake.rows["#crashes_by_app"] = []
    fake.csv = "application.name,crashes\r\nZoom,3\r\n"
    out = run(call(make(fake)[0], "export_saved_query", {"query_id": "#crashes_by_app", "parameters": {"app": "Zoom"}}))
    assert out["rows"] == [{"application.name": "Zoom", "crashes": "3"}] and not out["truncated"]
    assert "executedQuery" not in out
    assert fake.bodies("/api/v1/nql/export") == [{"queryId": "#crashes_by_app", "parameters": {"app": "Zoom"}}]


def test_export_saved_query_bounds_and_allowlist():
    fake = FakeNexthink()
    mcp, _ = make(fake)
    with pytest.raises(ToolError):
        run(call(mcp, "export_saved_query", {"query_id": "#health", "max_rows": 10_001}))
    with pytest.raises(ToolError):
        run(call(mcp, "export_saved_query", {"query_id": "#not_in_catalog"}))
    assert fake.requests == []
