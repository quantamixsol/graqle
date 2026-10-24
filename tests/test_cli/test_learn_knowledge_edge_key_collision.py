"""CR-DOG-03 (AC2) -- `graq learn knowledge` must survive a scanned graph
whose edges carry a `key` property, end-to-end through the real
``_graph_lock`` load -> modify -> ``to_networkx``/save cycle (no Neo4j;
tmp graph file only).

Before the fix, ``_graph_lock.__exit__`` (``graqle/cli/commands/learn.py``)
calling ``self._graph.to_networkx()`` on such a graph raised
``TypeError: MultiDiGraph.add_edge() got multiple values for keyword
argument 'key'`` -- exactly the dogfooding failure this CR reports.
"""

from __future__ import annotations

import json

from typer.testing import CliRunner

from graqle.cli.commands.learn import learn_app
from graqle.core.edge import CogniEdge
from graqle.core.graph import Graqle
from graqle.core.node import CogniNode

runner = CliRunner()


def test_learn_knowledge_survives_scanned_edge_key_property(tmp_path) -> None:
    graph_path = tmp_path / "graqle.json"

    graph = Graqle()
    graph.nodes["a"] = CogniNode(id="a", label="A", entity_type="Concept", description="a")
    graph.nodes["b"] = CogniNode(id="b", label="B", entity_type="Concept", description="b")
    edge = CogniEdge(id="e1", source_id="a", target_id="b")
    # Mirrors `graq scan repo` output: a stored edge property literally named 'key'.
    edge.properties = {"key": "scanned-key-value", "custom": "kept"}
    graph.edges["e1"] = edge
    graph.nodes["a"].outgoing_edges.append("e1")
    graph.nodes["b"].incoming_edges.append("e1")

    # Hand-written node-link JSON with a RAW 'key' edge attribute, as a scanner
    # emits it (non-multigraph, so networkx keeps 'key' as a plain attribute).
    # It must NOT be built via graph.to_networkx(): that is the code under test,
    # and going through it would hide the collision.
    data = {
        "directed": True,
        "multigraph": False,
        "graph": {},
        "nodes": [
            {"id": nid, "label": n.label, "type": n.entity_type, "description": n.description}
            for nid, n in graph.nodes.items()
        ],
        "links": [
            {
                "source": "a",
                "target": "b",
                "relationship": "RELATED_TO",
                "weight": 1.0,
                "key": "scanned-key-value",
                "custom": "kept",
            }
        ],
    }
    graph_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    result = runner.invoke(learn_app, [
        "knowledge", "GraQle is a knowledge graph SDK",
        "--graph", str(graph_path),
        "--no-semantic", "--no-extract",
    ])

    assert result.exit_code == 0, result.output
    assert "Knowledge taught" in result.output

    saved = json.loads(graph_path.read_text(encoding="utf-8"))
    links = saved.get("links", saved.get("edges", []))
    assert any(link.get("prop_key") == "scanned-key-value" for link in links), (
        "the scanned 'key' property must survive the learn_knowledge "
        "load -> to_networkx -> save round-trip, renamed not dropped"
    )
