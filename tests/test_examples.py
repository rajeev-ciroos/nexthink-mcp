from pathlib import Path

from nexthink_mcp.catalog import load_catalog

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def test_simulator_example_catalog_is_valid():
    catalog = load_catalog(EXAMPLES / "simulator_catalog.json")
    assert catalog.health_check_query_id in catalog.queries
    assert len(catalog.queries) >= 5
