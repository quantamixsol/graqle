"""CR-LEARN-01-C live proof on the scratch Neo4j CE instance (never the shared 7687).

Runs only when GRAQLE_TEST_NEO4J_CE_URI is set to a non-7687 URI. Proves, against a
real Neo4j-backed graph that is reloaded from the database between steps:
(a) learn of (ab,c) and (a,bc) persists two distinct nodes,
(b) re-learn of an identical fact dedups,
(c) a legacy-id node with equal fields is reused, one with different fields is not,
(d) graq_lessons sees a new lesson with no reload.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
from urllib.parse import urlparse

import pytest

from graqle.core.graph import Graqle
from graqle.plugins.mcp_dev_server import KogniDevServer, _learn_legacy_hash

from tests._neo4j_skip_guard import skip_no_live_neo4j

_URI = os.environ.get("GRAQLE_TEST_NEO4J_CE_URI", "")
_PASSWORD = os.environ.get("NEO4J_PASSWORD", "")

pytestmark = pytest.mark.integration


def _connector():
    parsed = urlparse(_URI)
    if not _URI or parsed.port in (None, 7687):
        skip_no_live_neo4j("GRAQLE_TEST_NEO4J_CE_URI unset or shared 7687")
    try:
        socket.create_connection((parsed.hostname, parsed.port), timeout=2).close()
    except OSError:
        skip_no_live_neo4j("scratch Neo4j CE not reachable")
    from graqle.connectors.neo4j import Neo4jConnector

    return Neo4jConnector(uri=_URI, username="neo4j", password=_PASSWORD)


def _wipe(conn):
    # Fail closed: never delete on the shared 7687 DBMS, and only remove the
    # node types these tests create (never a bare MATCH (n)).
    if urlparse(_URI).port in (None, 7687):
        raise RuntimeError("refusing to wipe shared 7687")
    with conn._get_driver().session(database=conn._database) as s:
        s.run(
            "MATCH (n:CogniNode) WHERE n.entity_type IN ['KNOWLEDGE', 'LESSON'] "
            "DETACH DELETE n"
        )


@pytest.fixture()
def conn():
    c = _connector()
    _wipe(c)
    try:
        yield c
    finally:
        _wipe(c)
        c.close()


def _server(conn):
    """Server whose graph is freshly loaded from Neo4j (as a new process would see it)."""
    g = Graqle.from_neo4j(uri=_URI, username="neo4j", password=_PASSWORD)
    g._neo4j_connector = conn
    s = KogniDevServer.__new__(KogniDevServer)
    s._graph_file = f"neo4j://{_URI}"
    s._graph = g
    s._kg_load_state = "LOADED"
    s._load_graph = lambda: g  # type: ignore[method-assign]
    return s, g


def _run(coro):
    return json.loads(asyncio.run(coro))


def _stored_ids(conn):
    # Only the node types these tests create (and _wipe removes); the scratch DB
    # holds unrelated nodes from other suites.
    nodes, _ = conn.load()
    return {
        nid for nid, n in nodes.items()
        if str(n.get("type") or n.get("entity_type") or "").upper()
        in ("KNOWLEDGE", "LESSON")
    }


def test_collision_pair_persists_two_nodes_and_identical_relearn_dedups(conn):
    s, _ = _server(conn)
    a = _run(s._handle_learn_knowledge({"domain": "ab", "description": "c"}))
    assert a["recorded"] is True and a["persistence"] == "neo4j", a
    s, _ = _server(conn)
    b = _run(s._handle_learn_knowledge({"domain": "a", "description": "bc"}))
    assert b["recorded"] is True and "deduplicated" not in b, b
    assert a["node_id"] != b["node_id"]
    assert {a["node_id"], b["node_id"]} <= _stored_ids(conn)

    s, _ = _server(conn)
    again = _run(s._handle_learn_knowledge({"domain": "ab", "description": "c"}))
    assert again["deduplicated"] is True and again["node_id"] == a["node_id"], again
    assert len(_stored_ids(conn)) == 2

    # Lessons: same boundary pair, two distinct persisted nodes.
    s, _ = _server(conn)
    la = _run(s._handle_learn_outcome(
        {"action": "ab", "outcome": "success", "components": ["c"], "lesson": "c"}))
    s, _ = _server(conn)
    lb = _run(s._handle_learn_outcome(
        {"action": "a", "outcome": "success", "components": ["c"], "lesson": "bc"}))
    assert la["node_id"] != lb["node_id"]
    assert {la["node_id"], lb["node_id"]} <= _stored_ids(conn)


def test_legacy_id_reused_only_when_fields_match(conn):
    legacy_k = _learn_legacy_hash("KNOWLEDGE", "ab", "c")
    legacy_l = _learn_legacy_hash("LESSON", "ab", "c")
    conn.save({
        f"knowledge_{legacy_k}": {
            "label": "old", "entity_type": "KNOWLEDGE", "description": "c",
            "properties": {"created": "20261201T000000", "domain": "ab"}},
        f"lesson_{legacy_l}": {
            "label": "c", "entity_type": "LESSON", "description": "c",
            "properties": {"action": "ab", "severity": "HIGH"}},
    }, {})
    assert {f"knowledge_{legacy_k}", f"lesson_{legacy_l}"} <= _stored_ids(conn)

    # Equal fields -> legacy node reused, nothing new written.
    s, _ = _server(conn)
    same = _run(s._handle_learn_knowledge({"domain": "ab", "description": "c"}))
    assert same["deduplicated"] is True and same["node_id"] == f"knowledge_{legacy_k}", same
    s, _ = _server(conn)
    same_l = _run(s._handle_learn_outcome(
        {"action": "ab", "outcome": "success", "components": ["c"], "lesson": "c"}))
    assert same_l["node_id"] == f"lesson_{legacy_l}", same_l
    assert len(_stored_ids(conn)) == 2

    # Different fields colliding on the legacy id -> not absorbed, new node persisted.
    s, _ = _server(conn)
    other = _run(s._handle_learn_knowledge({"domain": "a", "description": "bc"}))
    assert "deduplicated" not in other and other["node_id"] != f"knowledge_{legacy_k}", other
    s, _ = _server(conn)
    other_l = _run(s._handle_learn_outcome(
        {"action": "a", "outcome": "success", "components": ["c"], "lesson": "bc"}))
    assert other_l["node_id"] != f"lesson_{legacy_l}", other_l
    assert {other["node_id"], other_l["node_id"]} <= _stored_ids(conn)


def test_lessons_sees_new_lesson_without_reload(conn):
    s, _ = _server(conn)
    q = {"operation": "zebra deploy", "severity_filter": "all"}
    assert _run(s._handle_lessons(q))["count"] == 0
    learned = _run(s._handle_learn_outcome(
        {"action": "zebra deploy", "outcome": "failure", "components": ["c"],
         "lesson": "zebra deploy broke prod", "severity": "CRITICAL"}))
    assert learned["recorded"] is True, learned
    # Same server object, no reload: the new lesson is visible immediately.
    assert _run(s._handle_lessons(q))["count"] == 1
    assert learned["node_id"] in _stored_ids(conn)
