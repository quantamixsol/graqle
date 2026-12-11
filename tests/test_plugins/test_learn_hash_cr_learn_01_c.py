"""CR-LEARN-01-C: B-5 unambiguous learn hash, collision, legacy dual-read; B-3 no stale cache."""

from __future__ import annotations

import asyncio
import hashlib
import json

from graqle.core.graph import Graqle
from graqle.core.node import CogniNode
from graqle.plugins.mcp_dev_server import (
    KogniDevServer,
    _learn_content_hash,
    _learn_legacy_hash,
)


class _SpyConnector:
    def save(self, nodes, edges):
        pass


def _server():
    s = KogniDevServer.__new__(KogniDevServer)
    s._graph_file = "neo4j://bolt://localhost:7687"
    g = Graqle(nodes={}, edges={})
    g._neo4j_connector = _SpyConnector()
    s._graph = g
    s._kg_load_state = "LOADED"
    s._load_graph = lambda: g  # type: ignore[method-assign]
    return s, g


def _knowledge(s, **kw):
    return json.loads(asyncio.run(s._handle_learn_knowledge(kw)))


def _outcome(s, **kw):
    return json.loads(asyncio.run(s._handle_learn_outcome(kw)))


def test_legacy_hash_collides_new_hash_does_not():
    assert _learn_legacy_hash("K", "ab", "c") == _learn_legacy_hash("K", "a", "bc")
    assert _learn_content_hash("K", "ab", "c") != _learn_content_hash("K", "a", "bc")


def test_length_prefix_cannot_be_forged_by_field_content():
    assert _learn_content_hash("K", "1:a", "b") != _learn_content_hash("K", "1", "a:b")


def test_default_config_boundary_collision_gives_distinct_knowledge_nodes():
    s, g = _server()
    a = _knowledge(s, domain="ab", description="c")
    b = _knowledge(s, domain="a", description="bc")
    assert a["node_id"] != b["node_id"]
    assert "deduplicated" not in b
    assert len(g.nodes) == 2


def test_default_config_boundary_collision_gives_distinct_lesson_nodes():
    s, g = _server()
    a = _outcome(s, action="ab", outcome="success", components=["c"], lesson="c")
    b = _outcome(s, action="a", outcome="success", components=["c"], lesson="bc")
    assert a["node_id"] != b["node_id"]
    assert a["node_id"] in g.nodes and b["node_id"] in g.nodes


def _legacy_knowledge(g, domain, description):
    legacy = _learn_legacy_hash("KNOWLEDGE", domain, description)
    g.add_node(
        CogniNode(
            id=f"knowledge_{legacy}", label="old", entity_type="KNOWLEDGE",
            description=description,
            properties={"created": "20261201T000000", "domain": domain},
        )
    )
    return legacy


def test_legacy_node_with_matching_fields_is_reused():
    s, g = _server()
    legacy = _legacy_knowledge(g, "ops", "old fact")
    resp = _knowledge(s, domain="ops", description="old fact")
    assert resp["deduplicated"] is True and resp["node_id"] == f"knowledge_{legacy}"
    assert len(g.nodes) == 1


def test_legacy_node_with_different_fields_is_not_reused():
    s, g = _server()
    # Stored under the ambiguous id of ("ab","c"); incoming is ("a","bc").
    legacy = _legacy_knowledge(g, "ab", "c")
    resp = _knowledge(s, domain="a", description="bc")
    assert "deduplicated" not in resp
    assert resp["node_id"] != f"knowledge_{legacy}"
    assert len(g.nodes) == 2


def test_legacy_lesson_reused_only_when_fields_match():
    s, g = _server()
    legacy = _learn_legacy_hash("LESSON", "ab", "c")
    g.add_node(
        CogniNode(
            id=f"lesson_{legacy}", label="c", entity_type="LESSON", description="c",
            properties={"action": "ab", "severity": "HIGH"},
        )
    )
    same = _outcome(s, action="ab", outcome="success", components=["c"], lesson="c")
    assert same["node_id"] == f"lesson_{legacy}"
    other = _outcome(s, action="a", outcome="success", components=["c"], lesson="bc")
    assert other["node_id"] != f"lesson_{legacy}"


def test_lessons_and_preflight_see_new_lesson_without_reload():
    """B-3: no cache sits in front of graq_lessons / graq_preflight; both scan live graph."""
    s, g = _server()
    q = {"operation": "zebra deploy", "severity_filter": "all"}
    before = json.loads(asyncio.run(s._handle_lessons(q)))
    assert before["count"] == 0
    _outcome(s, action="zebra deploy", outcome="failure", components=["c"],
             lesson="zebra deploy broke prod", severity="CRITICAL")
    after = json.loads(asyncio.run(s._handle_lessons(q)))
    assert after["count"] == 1
    pre = json.loads(asyncio.run(s._handle_preflight({"action": "zebra deploy"})))
    assert len(pre["lessons"]) == 1 and pre["risk_level"] == "high"
    # Upsert of the same lesson with new severity is visible immediately too.
    g.nodes[after["lessons"][0]["id"]].properties["severity"] = "LOW"
    low = json.loads(asyncio.run(s._handle_lessons(
        {"operation": "zebra deploy", "severity_filter": "critical"})))
    assert low["count"] == 0


def test_entity_reply_checksum_stays_legacy():
    s, g = _server()
    resp = json.loads(asyncio.run(s._handle_learn_entity(
        {"entity_id": "e1", "entity_type": "product", "description": "d"})))
    assert resp["checksum"] == hashlib.sha256(b"PRODUCTe1d").hexdigest()
