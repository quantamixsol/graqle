"""CR-LEARN-01: rollback of a failed learn (M-3, M-6, B-4)."""

from __future__ import annotations

import asyncio
import json

from graqle.core.graph import Graqle
from graqle.plugins.mcp_dev_server import KogniDevServer, SaveGraphResult, SaveStatus


class _SpyConnector:
    def save(self, nodes, edges):
        return None


def _server():
    s = KogniDevServer.__new__(KogniDevServer)
    s._graph_file = "neo4j://bolt://localhost:7687"
    g = Graqle(nodes={}, edges={})
    g._neo4j_connector = _SpyConnector()
    s._graph = g
    s._kg_load_state = "LOADED"
    s._load_graph = lambda: g  # type: ignore[method-assign]
    return s, g


def _entity(s, **kw):
    return json.loads(asyncio.run(s._handle_learn_entity(kw)))


def test_failed_entity_save_restores_old_description():
    s, g = _server()
    s._save_graph = lambda graph: SaveGraphResult(SaveStatus.OK)  # type: ignore[method-assign]
    assert _entity(s, entity_id="acme", description="old text")["recorded"] is True
    s._save_graph = lambda graph: SaveGraphResult(SaveStatus.SAVE_FAILED)  # type: ignore[method-assign]
    resp = _entity(s, entity_id="acme", description="new text")
    assert resp["recorded"] is False
    assert g.nodes["acme"].description == "old text"


def test_failed_entity_save_of_new_entity_drops_node():
    s, g = _server()
    s._save_graph = lambda graph: SaveGraphResult(SaveStatus.SAVE_FAILED)  # type: ignore[method-assign]
    assert _entity(s, entity_id="fresh", description="x")["recorded"] is False
    assert "fresh" not in g.nodes


def test_rollback_removes_stale_edge_ids_from_neighbours():
    _, g = _server()
    g.add_node_simple("a", description="alpha")
    g.add_node_simple("b", description="beta")
    g.add_edge_simple("a", "b")
    eid = "a___RELATES_TO___b"
    assert eid in g.nodes["b"].incoming_edges
    KogniDevServer._rollback_knowledge_node(g, "a")
    assert "a" not in g.nodes and eid not in g.edges
    assert eid not in g.nodes["b"].incoming_edges


def test_rollback_with_previous_keeps_prior_edges_and_drops_new_ones():
    _, g = _server()
    g.add_node_simple("a", description="alpha")
    g.add_node_simple("b", description="beta")
    g.add_node_simple("c", description="gamma")
    g.add_edge_simple("a", "b")
    previous = g.nodes["a"]
    g.add_node_simple("a", description="replaced")
    g.add_edge_simple("a", "c")
    KogniDevServer._rollback_knowledge_node(g, "a", previous)
    assert g.nodes["a"] is previous and previous.description == "alpha"
    assert "a___RELATES_TO___b" in g.edges
    assert "a___RELATES_TO___c" not in g.edges
    assert "a___RELATES_TO___c" not in g.nodes["c"].incoming_edges


def test_no_durable_backend_rolls_back_knowledge_node():
    s, g = _server()
    g._neo4j_connector = None
    s._graph_file = None
    s._save_graph = lambda graph: SaveGraphResult(SaveStatus.NO_GRAPH_FILE)  # type: ignore[method-assign]
    resp = json.loads(asyncio.run(
        s._handle_learn_knowledge({"description": "orphan fact", "domain": "ops"})
    ))
    assert resp["recorded"] is False
    assert g.nodes == {}
