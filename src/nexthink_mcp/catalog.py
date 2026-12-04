"""The saved-query catalog: the only Nexthink queries this server will run.

Nexthink's NQL API runs saved queries by ID, not raw NQL text, and offers no way to list them. The catalog is the
MCP-side allowlist and the description the agent reads to pick a query. A Nexthink admin creates each query under
Administration > NQL API queries; the catalog entry must use the same ID and declare the same `$parameters`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .pii import is_pii_field

DEFAULT_CATALOG_PATH = Path(__file__).with_name("saved_queries.json")
QUERY_ID_RE = re.compile(r"^#[a-z0-9_]{2,255}$")
PARAM_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
MAX_PARAM_LEN = 200
# Defence in depth: it is unverified whether Nexthink substitutes parameters safely, so values that could end a string
# literal or start a new NQL statement are rejected rather than escaped.
_FORBIDDEN_PARAM_CHARS = set("\"'\\|`")


class CatalogError(ConfigError):
    """The saved-query catalog file is missing or invalid."""


@dataclass(frozen=True)
class QueryParameter:
    name: str
    description: str
    example: str | None = None


@dataclass(frozen=True)
class SavedQuery:
    id: str
    name: str
    description: str
    parameters: tuple[QueryParameter, ...] = ()
    fields: tuple[str, ...] = ()

    def public(self) -> dict:
        return {
            "queryId": self.id, "name": self.name, "description": self.description,
            "parameters": [{"name": p.name, "description": p.description, "example": p.example} for p in self.parameters],
            "fields": list(self.fields),
        }


@dataclass(frozen=True)
class Catalog:
    health_check_query_id: str
    queries: dict[str, SavedQuery]

    def get(self, query_id: str) -> SavedQuery:
        query = self.queries.get(query_id) if isinstance(query_id, str) else None
        if query is None:
            raise ValueError(f"unknown query_id {query_id!r}: call list_saved_queries for the allowed IDs")
        return query

    def bind(self, query_id: str, parameters: dict | None) -> tuple[SavedQuery, dict[str, str]]:
        """Return the query and its validated parameter values. Exactly the declared parameters are required."""
        query = self.get(query_id)
        given = parameters or {}
        if not isinstance(given, dict):
            raise ValueError("parameters must be an object of parameter name to value")
        declared = {p.name for p in query.parameters}
        missing, extra = sorted(declared - set(given)), sorted(set(given) - declared)
        if missing or extra:
            raise ValueError(
                f"{query_id} takes parameters {sorted(declared) or 'none'}"
                + (f"; missing {missing}" if missing else "") + (f"; unexpected {extra}" if extra else ""))
        return query, {name: _param_value(name, value) for name, value in given.items()}


def _param_value(name: str, value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"parameter {name} must be a string or number")
    v = str(value).strip()
    if not v or len(v) > MAX_PARAM_LEN or any(c in _FORBIDDEN_PARAM_CHARS or ord(c) < 32 for c in v):
        raise ValueError(
            f"parameter {name} must be 1-{MAX_PARAM_LEN} characters without quotes, backslashes, pipes, backticks or control characters")
    return v


def _text(entry: dict, key: str, where: str, required: bool = True) -> str | None:
    value = entry.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise CatalogError(f"{where}: '{key}' must be a non-empty string")
    return value.strip()


def _only(entry: Any, allowed: set[str], where: str) -> dict:
    if not isinstance(entry, dict):
        raise CatalogError(f"{where} must be an object")
    unknown = set(entry) - allowed
    if unknown:
        raise CatalogError(f"{where}: unknown keys {sorted(unknown)}")
    return entry


def parse_catalog(data: Any) -> Catalog:
    root = _only(data, {"healthCheckQueryId", "queries"}, "catalog")
    entries = root.get("queries")
    if not isinstance(entries, list) or not entries:
        raise CatalogError("catalog: 'queries' must be a non-empty list")
    queries: dict[str, SavedQuery] = {}
    for i, raw in enumerate(entries):
        where = f"queries[{i}]"
        entry = _only(raw, {"queryId", "name", "description", "parameters", "fields"}, where)
        qid = _text(entry, "queryId", where)
        if not QUERY_ID_RE.match(qid):
            raise CatalogError(f"{where}: queryId {qid!r} must match {QUERY_ID_RE.pattern}")
        if qid in queries:
            raise CatalogError(f"{where}: duplicate queryId {qid}")
        params_raw = entry.get("parameters", [])
        if not isinstance(params_raw, list):
            raise CatalogError(f"{where}: 'parameters' must be a list")
        params = []
        for j, p in enumerate(params_raw):
            pwhere = f"{where}.parameters[{j}]"
            p = _only(p, {"name", "description", "example"}, pwhere)
            pname = _text(p, "name", pwhere)
            if not PARAM_NAME_RE.match(pname) or pname in {x.name for x in params}:
                raise CatalogError(f"{pwhere}: parameter name {pname!r} is invalid or duplicated")
            example = _text(p, "example", pwhere, required=False)
            if example is not None:
                try:
                    _param_value(pname, example)
                except ValueError as exc:
                    raise CatalogError(f"{pwhere}: example is invalid: {exc}") from None
            params.append(QueryParameter(pname, _text(p, "description", pwhere), example))
        fields = entry.get("fields", [])
        if not isinstance(fields, list) or not all(isinstance(f, str) and f for f in fields):
            raise CatalogError(f"{where}: 'fields' must be a list of field names")
        if pii := [f for f in fields if is_pii_field(f)]:
            raise CatalogError(f"{where}: fields {pii} are personal data and are always dropped; remove them")
        queries[qid] = SavedQuery(qid, _text(entry, "name", where), _text(entry, "description", where), tuple(params), tuple(fields))
    health = _text(root, "healthCheckQueryId", "catalog")
    if health not in queries:
        raise CatalogError(f"catalog: healthCheckQueryId {health} is not in 'queries'")
    if queries[health].parameters:
        raise CatalogError(f"catalog: healthCheckQueryId {health} must not take parameters")
    return Catalog(health, queries)


def load_catalog(path: str | Path | None = None) -> Catalog:
    path = Path(path) if path else DEFAULT_CATALOG_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CatalogError(f"cannot read saved-query catalog {path}: {exc}") from None
    return parse_catalog(data)
