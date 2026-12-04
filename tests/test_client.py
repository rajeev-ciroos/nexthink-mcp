import httpx
import pytest

from nexthink_mcp.client import NexthinkClient
from nexthink_mcp.errors import NexthinkError
from tests.fakes import RESULTS_URL, SETTINGS, FakeNexthink, _instant, make, run


def test_execute_sends_query_id_to_v2_and_truncates():
    fake = FakeNexthink()
    fake.rows["#health"] = [{"n": i} for i in range(5)]
    _, client = make(fake)
    res = run(client.execute("#health", None, 3))
    assert fake.bodies("/api/v2/nql/execute") == [{"queryId": "#health"}]
    assert res.truncated and len(res.rows) == 3 and res.total_rows == 5
    assert res.executed_query == "devices | list n" and res.executed_at == "2026-11-17T12:00:00"
    fake.rows["#crashes_by_app"] = []
    run(client.execute("#crashes_by_app", {"app": "Zoom"}, 1))
    assert fake.bodies("/api/v2/nql/execute")[-1] == {"queryId": "#crashes_by_app", "parameters": {"app": "Zoom"}}


def test_execute_rejects_max_rows_outside_nexthink_limit():
    _, client = make(FakeNexthink())
    with pytest.raises(ValueError):
        run(client.execute("#health", None, 1001))


def test_error_detail_comes_from_embedded_errors_and_404_hint():
    _, client = make(FakeNexthink())
    with pytest.raises(NexthinkError) as exc:
        run(client.execute("", None, 1))
    assert exc.value.status == 400 and "queryId: must not be blank" in str(exc.value)
    with pytest.raises(NexthinkError) as exc:
        run(client.execute("#missing", None, 1))
    assert exc.value.status == 404 and "saved query" in exc.value.hint


def test_token_is_cached_refreshed_on_401_and_retries_busy():
    fake = FakeNexthink()
    _, client = make(fake)
    run(client.execute("#health", None, 1))
    run(client.execute("#health", None, 1))
    assert fake.token_calls == 1
    fake.revoke_token_once = True
    run(client.execute("#health", None, 1))
    assert fake.token_calls == 2
    fake.fail_next = [503, 429]
    assert run(client.execute("#health", None, 1)).rows == [{"n": 1}]
    fake.fail_next = [503] * 4
    with pytest.raises(NexthinkError) as exc:
        run(client.execute("#health", None, 1))
    assert exc.value.status == 503


def test_export_polls_downloads_csv_without_bearer_and_truncates():
    fake = FakeNexthink()
    fake.csv = "application.name,crashes\r\nZoom,3\r\nTeams,1\r\nOutlook,0\r\n"
    _, client = make(fake)
    res = run(client.export("#health", None, 2))
    assert res.rows == [{"application.name": "Zoom", "crashes": "3"}, {"application.name": "Teams", "crashes": "1"}]
    assert res.truncated and res.total_rows == 3
    assert len([r for r in fake.requests if r.url.path == "/api/v1/nql/status/abc"]) == 3
    download = next(r for r in fake.requests if r.url.host == "files.test")
    assert "authorization" not in download.headers and str(download.url) == RESULTS_URL


def test_personal_data_is_dropped_from_execute_and_export_rows():
    fake = FakeNexthink()
    fake.rows["#health"] = [{
        "device.name": "PC1", "user.name": "a@b", "user_upn": "a@b", "device.login.last_login_user_name": "x",
        "device.public_ip.ip_address": "192.0.2.1", "connection.event.destination.ip_address": "192.0.2.2",
        "device.location.site": "SITE_A", "m_users_with_errors_": "3",
    }]
    fake.csv = "device.name,user_name,user.ad.full_name,device.location.site\r\nPC1,x,X Y,SITE_A\r\n"
    _, client = make(fake)
    assert run(client.execute("#health", None, 1)).rows == [{
        "device.name": "PC1", "connection.event.destination.ip_address": "192.0.2.2",
        "device.location.site": "SITE_A", "m_users_with_errors_": "3",
    }]
    assert run(client.export("#health", None, 1)).rows == [{"device.name": "PC1", "device.location.site": "SITE_A"}]


@pytest.mark.parametrize(("status", "code"), [
    ({"status": "ERROR", "errorDescription": "boom"}, "EXPORT_FAILED"),
    ({"status": "WEIRD"}, "EXPORT_UNEXPECTED_STATUS"),
    ({"status": "COMPLETED", "resultsFileUrl": "http://files.test/x"}, "EXPORT_BAD_URL"),
    ({"status": "COMPLETED"}, "EXPORT_BAD_URL"),
])
def test_export_failure_states(status, code):
    fake = FakeNexthink()
    fake.status_script = [status]
    _, client = make(fake)
    with pytest.raises(NexthinkError) as exc:
        run(client.export("#health", None, 10))
    assert exc.value.code == code
    assert not any(r.url.host == "files.test" for r in fake.requests)


def test_export_times_out():
    fake = FakeNexthink()
    fake.status_script = [{"status": "IN_PROGRESS"}]
    client = NexthinkClient(SETTINGS, transport=httpx.MockTransport(fake), sleep=_instant, poll_interval_s=0, export_timeout_s=0)
    with pytest.raises(NexthinkError) as exc:
        run(client.export("#health", None, 10))
    assert exc.value.code == "EXPORT_TIMEOUT"


def test_export_refuses_oversized_results_file(monkeypatch):
    monkeypatch.setattr("nexthink_mcp.client.EXPORT_MAX_BYTES", 10)
    fake = FakeNexthink()
    fake.csv = "n\r\n" + "1\r\n" * 20
    _, client = make(fake)
    with pytest.raises(NexthinkError) as exc:
        run(client.export("#health", None, 10))
    assert exc.value.code == "EXPORT_TOO_LARGE"


def test_secret_never_in_errors_or_repr():
    fake = FakeNexthink()
    fake.fail_next = [403]
    _, client = make(fake)
    with pytest.raises(NexthinkError) as exc:
        run(client.execute("#health", None, 1))
    assert "s3cr3t" not in str(exc.value) and "s3cr3t" not in repr(SETTINGS)
