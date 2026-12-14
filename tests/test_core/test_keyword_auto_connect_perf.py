"""CR-LEARN-01 B-3: _keyword_auto_connect neighbour-set semantics."""

from __future__ import annotations

from graqle.core.graph import Graqle


def _legacy(g: Graqle, new_ids: list[str], max_edges: int = 20) -> list[tuple[str, str]]:
    """Reference implementation (full edge scan per candidate), returns pairs."""
    stop = {"the", "a", "an", "is", "in", "to", "of", "and", "for",
            "it", "on", "with", "as", "at", "by", "this", "that"}
    added: list[tuple[str, str]] = []
    for new_id in new_ids:
        n = g.nodes.get(new_id)
        if not n or not n.description:
            continue
        words = set(n.description.lower().split()) - stop
        if len(words) < 2:
            continue
        for nid, node in g.nodes.items():
            if nid == new_id or not node.description:
                continue
            if g.get_edges_between(new_id, nid):
                continue
            if len(words & (set(node.description.lower().split()) - stop)) >= 3:
                g.add_edge_simple(new_id, nid, relation="RELATED_TO")
                added.append((new_id, nid))
                if len(added) >= max_edges:
                    return added
    return added


def _graph(n: int = 12) -> Graqle:
    g = Graqle()
    for i in range(n):
        g.add_node_simple(f"n{i}", description="alpha beta gamma delta word%d" % (i % 3))
    return g


def _pairs(g: Graqle) -> list[tuple[str, str]]:
    return [(e.source_id, e.target_id) for e in g.edges.values()]


def test_matches_legacy_order_and_cap():
    for cap in (3, 20):
        g1, g2 = _graph(), _graph()
        expected = _legacy(g1, ["n0", "n1"], cap)
        assert g2._keyword_auto_connect(["n0", "n1"], max_edges=cap) == len(expected)
        assert _pairs(g2) == expected


def test_preexisting_edge_prevents_duplicate_either_direction():
    g = _graph(4)
    g.add_edge_simple("n2", "n0", relation="CUSTOM")  # reverse direction
    g.add_edge_simple("n0", "n3", relation="CUSTOM")
    g._keyword_auto_connect(["n0"])
    related = [e for e in g.edges.values() if e.relationship == "RELATED_TO"]
    assert {(e.source_id, e.target_id) for e in related} == {("n0", "n1")}


def test_stale_edge_id_after_rollback_does_not_suppress_valid_edge():
    g = _graph(3)
    edge = g.add_edge_simple("n0", "n1", relation="RELATED_TO")
    del g.edges[edge.id]  # rollback leaves id in node edge lists
    assert edge.id in g.nodes["n0"].outgoing_edges
    assert g._keyword_auto_connect(["n0"]) == 2
    assert ("n0", "n1") in _pairs(g)


def test_empty_graph_and_single_node_add_no_edges():
    g = Graqle()
    assert g._keyword_auto_connect(["missing"]) == 0
    g.add_node_simple("only", description="alpha beta gamma delta")
    assert g._keyword_auto_connect(["only"]) == 0
    assert not g.edges
