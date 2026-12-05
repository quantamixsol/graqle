"""CR-DOG-03 — `to_networkx` crashes on an edge property named `key`.

networkx's ``MultiDiGraph.add_edge()`` reserves ``u_for_edge``, ``v_for_edge``
and ``key`` as its own parameters; ``Graqle.to_networkx`` also passes
``relationship``/``weight`` explicitly. An edge carrying any of these as a
stored property (e.g. from ``graq scan repo`` output) collided with
``TypeError: MultiDiGraph.add_edge() got multiple values for keyword
argument 'key'`` before this fix. ``relationship``/``weight`` duplicates are
dropped (same value, no data loss); ``key``/``u_for_edge``/``v_for_edge`` are
renamed under ``prop_*`` so the stored value survives — same pattern as the
node fix in #383 (``tests/test_core/test_neo4j_loader_pops_type.py``).
"""

from __future__ import annotations

import pytest


class TestToNetworkxEdgeKeyCollision:
    def test_stored_key_property_no_longer_crashes(self) -> None:
        pytest.importorskip("networkx")
        from graqle.core.edge import CogniEdge
        from graqle.core.graph import Graqle
        from graqle.core.node import CogniNode

        graph = Graqle()
        graph.nodes["a"] = CogniNode(id="a", label="A", entity_type="Concept")
        graph.nodes["b"] = CogniNode(id="b", label="B", entity_type="Concept")
        edge = CogniEdge(id="e1", source_id="a", target_id="b")
        edge.properties = {
            "key": "scanned-key-value",
            "relationship": "LEGACY_REL",
            "weight": 0.1,
            "custom": "kept",
        }
        graph.edges["e1"] = edge
        graph.nodes["a"].outgoing_edges = ["e1"]
        graph.nodes["b"].incoming_edges = ["e1"]

        G = graph.to_networkx()

        attrs = G.get_edge_data("a", "b", key="e1")
        assert attrs is not None
        # the internal edge id wins as the networkx multigraph key
        assert attrs["custom"] == "kept"
        # the stored 'key' value is preserved, renamed, not dropped
        assert attrs["prop_key"] == "scanned-key-value"
        # the genuine relationship/weight come from the edge's own fields
        assert attrs["relationship"] == "RELATED_TO"
        assert attrs["weight"] == 1.0

    def test_stored_u_for_edge_and_v_for_edge_properties_preserved(self) -> None:
        pytest.importorskip("networkx")
        from graqle.core.edge import CogniEdge
        from graqle.core.graph import Graqle
        from graqle.core.node import CogniNode

        graph = Graqle()
        graph.nodes["a"] = CogniNode(id="a", label="A", entity_type="Concept")
        graph.nodes["b"] = CogniNode(id="b", label="B", entity_type="Concept")
        edge = CogniEdge(id="e1", source_id="a", target_id="b")
        edge.properties = {
            "u_for_edge": "legacy-u",
            "v_for_edge": "legacy-v",
        }
        graph.edges["e1"] = edge
        graph.nodes["a"].outgoing_edges = ["e1"]
        graph.nodes["b"].incoming_edges = ["e1"]

        G = graph.to_networkx()

        attrs = G.get_edge_data("a", "b", key="e1")
        assert attrs["prop_u_for_edge"] == "legacy-u"
        assert attrs["prop_v_for_edge"] == "legacy-v"

    def test_edge_without_reserved_properties_is_unaffected(self) -> None:
        pytest.importorskip("networkx")
        from graqle.core.edge import CogniEdge
        from graqle.core.graph import Graqle
        from graqle.core.node import CogniNode

        graph = Graqle()
        graph.nodes["a"] = CogniNode(id="a", label="A", entity_type="Concept")
        graph.nodes["b"] = CogniNode(id="b", label="B", entity_type="Concept")
        edge = CogniEdge(id="e1", source_id="a", target_id="b")
        edge.properties = {"custom": "value"}
        graph.edges["e1"] = edge
        graph.nodes["a"].outgoing_edges = ["e1"]
        graph.nodes["b"].incoming_edges = ["e1"]

        G = graph.to_networkx()

        attrs = G.get_edge_data("a", "b", key="e1")
        assert attrs["custom"] == "value"
        assert "prop_key" not in attrs
