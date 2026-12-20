"""CR-LEARN-01 item 3: write-through reply for entity and outcome learn modes."""

from __future__ import annotations

import asyncio
import hashlib
import json

from graqle.core.graph import Graqle
from graqle.plugins.mcp_dev_server import KogniDevServer, SaveGraphResult, SaveStatus


class _SpyConnector:
    def __init__(self):
        self.calls = 0

    def save(self, nodes, edges):
        self.calls += 1


def _server():
    s = KogniDevServer.__new__(KogniDevServer)
    s._graph_file = "neo4j://bolt://localhost:7687"
    g = Graqle(nodes={}, edges={})
    spy = _SpyConnector()
    g._neo4j_connector = spy
    s._graph = g
    s._kg_load_state = "LOADED"
    s._load_graph = lambda: g  # type: ignore[method-assign]
    return s, g, spy


def _entity(s, **kw):
    return json.loads(asyncio.run(s._handle_learn_entity(kw)))


def _outcome(s, **kw):
    return json.loads(asyncio.run(s._handle_learn_outcome(kw)))


def test_entity_reply_carries_write_through_fields():
    s, g, spy = _server()
    resp = _entity(s, entity_id="prod_x", entity_type="product", description="d")
    assert resp["recorded"] is True and resp["persisted"] is True
    assert resp["node_id"] == "prod_x" and resp["committed_at"]
    assert resp["checksum"] == hashlib.sha256(b"PRODUCTprod_xd").hexdigest()
    assert spy.calls == 1


def test_entity_failed_save_rolls_back_new_node():
    s, g, _ = _server()
    s._save_graph = lambda graph: SaveGraphResult(SaveStatus.SAVE_FAILED)  # type: ignore[method-assign]
    resp = _entity(s, entity_id="prod_y", description="d")
    assert resp["recorded"] is False
    assert "prod_y" not in g.nodes


def test_entity_backend_failure_keeps_preexisting_node():
    s, g, spy = _server()
    _entity(s, entity_id="prod_z", description="old")
    assert "prod_z" in g.nodes

    def boom(nodes, edges):
        raise RuntimeError("down")

    spy.save = boom  # type: ignore[method-assign]
    resp = _entity(s, entity_id="prod_z", description="new")
    assert resp["recorded"] is False and resp["error_code"] == "SAVE_FAILED"
    assert "prod_z" in g.nodes


def test_outcome_lesson_id_is_content_addressed_and_reply_fields():
    s, g, _ = _server()
    resp = _outcome(
        s, action="deploy", outcome="failure", components=["c"], lesson="never skip tests"
    )
    expected = hashlib.sha256("6:LESSON6:deploy16:never skip tests".encode()).hexdigest()
    assert resp["recorded"] is True and resp["persisted"] is True
    assert resp["node_id"] == f"lesson_{expected}" == resp["lesson_node_id"]
    assert resp["checksum"] == expected and resp["committed_at"]
    assert g.nodes[resp["node_id"]].properties["severity"] == "HIGH"


def test_outcome_same_second_different_lessons_do_not_overwrite():
    s, g, _ = _server()
    a = _outcome(s, action="a", outcome="success", components=["c"], lesson="one")
    b = _outcome(s, action="a", outcome="success", components=["c"], lesson="two")
    assert a["node_id"] != b["node_id"]
    assert a["node_id"] in g.nodes and b["node_id"] in g.nodes


def test_outcome_invalid_severity_rejected_fail_closed():
    s, g, spy = _server()
    resp = _outcome(
        s, action="a", outcome="success", components=["c"], lesson="l", severity="URGENT"
    )
    assert resp["recorded"] is False and resp["error_code"] == "INVALID_SEVERITY"
    assert not g.nodes and spy.calls == 0


def test_outcome_invalid_severity_leaves_edge_weights_unchanged():
    from graqle.core.edge import CogniEdge
    from graqle.core.node import CogniNode

    s, g, spy = _server()
    for nid in ("n1", "n2"):
        g.add_node(CogniNode(id=nid, label=nid, entity_type="MODULE", description=nid))
    edge = CogniEdge(id="e12", source_id="n1", target_id="n2", relationship="R", weight=1.0)
    g.add_edge(edge)
    s._find_node = lambda name: g.nodes.get(name)  # type: ignore[method-assign]
    resp = _outcome(
        s, action="a", outcome="failure", components=["n1", "n2"], lesson="l", severity="URGENT"
    )
    assert resp["recorded"] is False and resp["error_code"] == "INVALID_SEVERITY"
    assert edge.weight == 1.0 and spy.calls == 0
    assert len(g.nodes) == 2


def test_outcome_explicit_severity_stored():
    s, g, _ = _server()
    resp = _outcome(
        s, action="a", outcome="success", components=["c"], lesson="l", severity="low"
    )
    assert g.nodes[resp["node_id"]].properties["severity"] == "LOW"


def test_outcome_failed_save_rolls_back_lesson():
    s, g, _ = _server()
    s._save_graph = lambda graph: SaveGraphResult(SaveStatus.SAVE_FAILED)  # type: ignore[method-assign]
    resp = _outcome(s, action="a", outcome="failure", components=["c"], lesson="l")
    assert resp["recorded"] is False
    assert g.nodes == {}
