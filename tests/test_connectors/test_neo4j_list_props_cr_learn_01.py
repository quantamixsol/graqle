"""CR-LEARN-01 item 2: Neo4jConnector.save() persists homogeneous string lists."""

from __future__ import annotations

import pytest

from graqle.connectors.neo4j import Neo4jConnector


class _Session:
    def __init__(self, calls):
        self._calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, **params):
        self._calls.append((query, params))
        return []


class _Driver:
    def __init__(self):
        self.calls = []

    def session(self, **_kw):
        return _Session(self.calls)


def _save(props):
    conn = Neo4jConnector.__new__(Neo4jConnector)
    conn._database = "neo4j"
    driver = _Driver()
    conn._get_driver = lambda: driver  # type: ignore[method-assign]
    conn.save({"n1": {"label": "n1", "properties": props}}, {})
    rows = [p["rows"] for _, p in driver.calls if "rows" in p]
    return rows[0][0]


def test_string_list_is_persisted():
    assert _save({"tags": ["a", "b"]})["tags"] == ["a", "b"]


def test_tuple_of_strings_is_persisted_as_list():
    assert _save({"tags": ("a", "b")})["tags"] == ["a", "b"]


@pytest.mark.parametrize(
    "value",
    [[], (), ["a", 1], [1, 2], [None], [["a"]], [{"k": "v"}]],
)
def test_empty_or_mixed_lists_are_dropped_fail_closed(value):
    assert "tags" not in _save({"tags": value})


def test_scalar_properties_still_persisted():
    row = _save({"severity": "HIGH", "hits": 3})
    assert row["severity"] == "HIGH" and row["hits"] == 3
