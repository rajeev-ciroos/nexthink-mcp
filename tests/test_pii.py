import pytest

from nexthink_mcp.pii import drop_pii, is_pii_field


@pytest.mark.parametrize("name", [
    "user.name", "user.uid", "user.ad.full_name", "last_logged_on_user.name", "last_logged_on_user.uid",
    "device.user.sid", "user_upn", "device.login.last_login_user_name", "public_ip.ip_address",
])
def test_identity_fields_are_dropped(name):
    assert is_pii_field(name)


@pytest.mark.parametrize("name", [
    "device.name", "site.name", "application.name", "m_users_with_errors_", "network.ip_subnet", "boot.duration_s",
])
def test_non_identity_fields_are_kept(name):
    assert not is_pii_field(name)


def test_drop_pii_removes_only_identity_columns():
    row = {"name": "PC1", "last_logged_on_user.name": "Jane Doe", "site.name": "HQ"}
    assert drop_pii([row]) == [{"name": "PC1", "site.name": "HQ"}]
