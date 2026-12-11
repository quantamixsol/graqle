"""CR-LEARN-01 item 4: learn write path is node-scoped and indexed.

The time budget below only guards the in-memory path against a regression
(Neo4j is mocked with a spy connector). It is NOT a real-latency claim and
makes no statement about live Neo4j timings. The scratch-instance timing run
for this PR is posted by the control room for the exact PR head, not recorded
in this repository.
"""

from __future__ import annotations

import asyncio
import json
import time

from graqle.connectors.neo4j import Neo4jConnector
from graqle.core.graph import Graqle
from graqle.core.node import CogniNode
from graqle.plugins.mcp_dev_server import KogniDevServer

_BUDGET_SECONDS = 2.0
_GRAPH_SIZE = 8000


_CONSTRAINT_ROW = {"labelsOrTypes": ["CogniNode"], "properties": ["id"], "type": "UNIQUENESS"}
_INDEX_ROW = {"labelsOrTypes": ["CogniNode"], "properties": ["entity_type"]}


class _Session:
    def __init__(self, log, constraints, indexes, fail=False):
        self._log, self._fail = log, fail
        self._constraints, self._indexes = constraints, indexes

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def run(self, stmt, **params):
        if self._fail:
            raise RuntimeError("boom")
        self._log.append(stmt)
        if stmt.startswith("SHOW CONSTRAINTS"):
            return list(self._constraints)
        if stmt.startswith("SHOW INDEXES"):
            return list(self._indexes)
        return []


class _Driver:
    def __init__(self, constraints=(), indexes=(), fail=False):
        self.log = []
        self._args = (constraints, indexes, fail)

    def session(self, **_kw):
        return _Session(self.log, *self._args)


def _connector(constraints=(), indexes=(), fail=False):
    conn = Neo4jConnector.__new__(Neo4jConnector)
    conn._database = "neo4j"
    driver = _Driver(constraints, indexes, fail)
    conn._get_driver = lambda: driver  # type: ignore[method-assign]
    return conn, driver


def _no_ddl(driver):
    return not any(s.startswith(("CREATE", "DROP")) for s in driver.log)


def test_check_only_issues_no_create_when_indexes_present():
    conn, driver = _connector([_CONSTRAINT_ROW], [_INDEX_ROW])
    assert conn.ensure_learn_indexes() is True
    assert driver.log == [
        "SHOW CONSTRAINTS YIELD labelsOrTypes, properties, type",
        "SHOW INDEXES YIELD labelsOrTypes, properties",
    ]
    assert _no_ddl(driver)


def test_missing_indexes_warn_and_issue_no_create(caplog):
    conn, driver = _connector()
    with caplog.at_level("WARNING"):
        assert conn.ensure_learn_indexes() is False
        assert conn.ensure_learn_indexes() is False
    assert _no_ddl(driver)
    warnings = [r for r in caplog.records if "neo4j-learn-indexes" in r.getMessage()]
    assert len(warnings) == 1
    assert "id constraint and entity_type index" in warnings[0].getMessage()


def test_only_one_missing_is_reported():
    conn, driver = _connector([_CONSTRAINT_ROW], [])
    assert conn.ensure_learn_indexes() is False
    assert _no_ddl(driver)


def test_check_is_cached_once_present():
    conn, driver = _connector([_CONSTRAINT_ROW], [_INDEX_ROW])
    conn.ensure_learn_indexes()
    n = len(driver.log)
    conn.ensure_learn_indexes()
    assert len(driver.log) == n


def test_check_failure_does_not_raise_and_retries_later():
    conn, driver = _connector(fail=True)
    assert conn.ensure_learn_indexes() is False
    assert getattr(conn, "_learn_indexes_ready", False) is False
    assert _no_ddl(driver)


def test_explicit_create_issues_if_not_exists_statements():
    conn, driver = _connector()
    conn.create_learn_indexes()
    joined = " ".join(driver.log)
    assert "REQUIRE n.id IS UNIQUE" in joined
    assert "ON (n.entity_type)" in joined
    assert all("IF NOT EXISTS" in s for s in driver.log)


def test_explicit_cli_command_calls_create_not_ensure(monkeypatch):
    from graqle.cli.commands import neo4j_import

    calls = []

    class _Conn:
        def validate(self):
            return True

        def create_learn_indexes(self):
            calls.append("create")

        def close(self):
            calls.append("close")

    monkeypatch.setattr(neo4j_import, "_get_connector", lambda: _Conn())
    neo4j_import.neo4j_learn_indexes_cmd()
    assert calls == ["create", "close"]


class _SpyConnector:
    def __init__(self):
        self.saved_nodes: dict = {}
        self.saved_edges: dict = {}
        self.index_calls = 0

    def ensure_learn_indexes(self):
        self.index_calls += 1
        return True

    def save(self, nodes, edges):
        self.saved_nodes.update(nodes)
        self.saved_edges.update(edges)


def test_learn_on_8k_graph_writes_only_new_node_within_budget():
    nodes = {
        f"n{i}": CogniNode(id=f"n{i}", label=f"n{i}", entity_type="Entity", description=f"node {i}")
        for i in range(_GRAPH_SIZE)
    }
    g = Graqle(nodes=nodes, edges={})
    spy = _SpyConnector()
    g._neo4j_connector = spy
    s = KogniDevServer.__new__(KogniDevServer)
    s._graph_file = "neo4j://bolt://localhost:7687"
    s._graph = g
    s._kg_load_state = "LOADED"
    s._load_graph = lambda: g  # type: ignore[method-assign]

    start = time.perf_counter()
    resp = json.loads(
        asyncio.run(
            s._handle_learn_knowledge({"description": "fast lesson", "domain": "ops"})
        )
    )
    elapsed = time.perf_counter() - start

    assert resp["recorded"] is True and resp["persisted"] is True
    assert elapsed < _BUDGET_SECONDS
    assert spy.index_calls == 1
    assert list(spy.saved_nodes) == [resp["node_id"]]
    assert len(spy.saved_nodes) < _GRAPH_SIZE
