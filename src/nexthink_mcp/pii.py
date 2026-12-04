"""Drop personal data from Nexthink rows before anything else touches them.

The agent investigates fleet-wide outages and never needs to know who a user is, so identity columns are removed
by name as soon as a response is parsed. The rule is deliberately broad: a false positive costs a column the agent
did not need; a false negative leaks personal data to a third party.

Dropped: any `user.*` field, including a prefixed one such as `last_logged_on_user.name`; any field whose last segment names a person (user name, UPN, email, full name, SID),
including NQL aliases such as `user_name` or `last_login_user_name`; and a device's public IP address.
Kept: device names, sites, locations, destination (server) IPs and counts such as `m_users_with_errors_`.
"""
from __future__ import annotations

import re

_PII_FIELD_RE = re.compile(
    r"(^|[._])user\."  # user.name, user.upn, last_logged_on_user.name, device.user.sid, ...
    r"|(^|[._])(user_?name|upn|e_?mail(_address)?|full_name|sid)(_|$)"
    r"|(^|\.)public_ip\.ip_address$",
    re.IGNORECASE,
)


def is_pii_field(name: str) -> bool:
    return bool(_PII_FIELD_RE.search(name))


def drop_pii(rows: list[dict]) -> list[dict]:
    return [{k: v for k, v in row.items() if not is_pii_field(k)} for row in rows]
