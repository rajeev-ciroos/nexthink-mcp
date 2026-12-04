import copy
import json

import pytest

from nexthink_mcp.catalog import DEFAULT_CATALOG_PATH, CatalogError, load_catalog, parse_catalog

VALID = {
    "healthCheckQueryId": "#health",
    "queries": [
        {"queryId": "#health", "name": "Health", "description": "One row."},
        {"queryId": "#by_app", "name": "By app", "description": "d",
         "parameters": [{"name": "app", "description": "Application", "example": "Zoom"}]},
    ],
}


def _with(change):
    data = copy.deepcopy(VALID)
    change(data)
    return data


def test_bundled_catalog_is_valid():
    catalog = load_catalog()
    assert catalog.health_check_query_id in catalog.queries
    assert json.loads(DEFAULT_CATALOG_PATH.read_text(encoding="utf-8"))["queries"]


def test_numbers_are_bound_as_strings_and_trimmed():
    _, values = parse_catalog(VALID).bind("#by_app", {"app": 42})
    assert values == {"app": "42"}
    _, values = parse_catalog(VALID).bind("#by_app", {"app": "  Zoom  "})
    assert values == {"app": "Zoom"}
    with pytest.raises(ValueError):
        parse_catalog(VALID).bind("#by_app", {"app": True})


@pytest.mark.parametrize("change", [
    lambda d: d.update(extra=1),
    lambda d: d.update(queries=[]),
    lambda d: d["queries"][0].update(queryId="no-hash"),
    lambda d: d["queries"][0].update(queryId="#UPPER"),
    lambda d: d["queries"].append(copy.deepcopy(d["queries"][0])),
    lambda d: d["queries"][0].update(nql="devices"),
    lambda d: d["queries"][0].update(description=""),
    lambda d: d["queries"][1]["parameters"].append({"name": "app", "description": "dup"}),
    lambda d: d["queries"][1]["parameters"][0].update(name="1bad"),
    lambda d: d["queries"][1]["parameters"][0].update(example="it's"),
    lambda d: d["queries"][0].update(fields=[""]),
    lambda d: d["queries"][0].update(fields=["device.name", "user.name"]),
    lambda d: d.update(healthCheckQueryId="#missing"),
    lambda d: d.update(healthCheckQueryId="#by_app"),
])
def test_invalid_catalogs_are_rejected(change):
    with pytest.raises(CatalogError):
        parse_catalog(_with(change))


def test_load_catalog_reports_unreadable_file(tmp_path):
    with pytest.raises(CatalogError, match="cannot read"):
        load_catalog(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(CatalogError, match="cannot read"):
        load_catalog(bad)
