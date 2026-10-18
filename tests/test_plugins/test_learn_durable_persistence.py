"""LEARN-01: ``graq_learn`` returns ``recorded: true`` only when durable.

Per backend:

* JSON graph file -> learn, then reload in a NEW process -> node present.
* Neo4j (scratch CE only, never the shared 7687) -> learn, then reload in a
  NEW process -> node present.
* No durable path (no graph file, no Neo4j connector) -> ``recorded: false``
  with ``error_code: NO_DURABLE_BACKEND`` and a reason, for every learn mode.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
from urllib.parse import urlparse

import pytest

from graqle.core.edge import CogniEdge
from graqle.core.graph import Graqle
from graqle.core.node import CogniNode
from graqle.plugins.mcp_dev_server import KogniDevServer

from tests._neo4j_skip_guard import skip_no_live_neo4j


def _node(nid: str) -> CogniNode:
    return CogniNode(id=nid, label=nid, entity_type="Module", description=f"d {nid}")


def _graph() -> Graqle:
    return Graqle(
        nodes={"a.py": _node("a.py"), "b.py": _node("b.py")},
        edges={
            "e1": CogniEdge(
                id="e1", source_id="a.py", target_id="b.py",
                relationship="IMPORTS", weight=1.0,
            )
        },
    )


def _server(graph: Graqle, graph_file: object) -> KogniDevServer:
    s = KogniDevServer.__new__(KogniDevServer)
    s._graph_file = graph_file
    s._graph = graph
    s._kg_load_state = "LOADED"
    s._load_graph = lambda: graph  # type: ignore[method-assign]
    return s


def _learn_all_modes(server: KogniDevServer) -> dict[str, dict]:
    run = lambda coro: json.loads(asyncio.run(coro))  # noqa: E731
    return {
        "knowledge": run(server._handle_learn_knowledge(
            {"description": "durable fact", "domain": "technical"})),
        "entity": run(server._handle_learn_entity(
            {"entity_id": "durable_entity", "description": "e"})),
        "outcome": run(server._handle_learn_outcome({
            "action": "did x", "outcome": "success",
            "components": ["a.py", "b.py"], "lesson": "durable lesson",
        })),
        "pause_pick": run(server._handle_pause_pick({
            "kind": "pause_pick", "pause_id": "pp_1", "task_hash": "abcd1234",
            "picked_label": "x",
        })),
    }


class _SpyConnector:
    def __init__(self) -> None:
        self.saved_nodes: dict = {}
        self.saved_edges: dict = {}

    def save(self, nodes: dict, edges: dict) -> None:
        self.saved_nodes.update(nodes)
        self.saved_edges.update(edges)


class _FailingConnector:
    def save(self, nodes: dict, edges: dict) -> None:
        raise RuntimeError("backend down")


# ── no durable path ──────────────────────────────────────────────────────────


class TestNoDurablePath:
    @pytest.mark.parametrize("graph_file", [None, "neo4j://bolt://localhost:7690"])
    def test_every_mode_reports_not_recorded(self, graph_file) -> None:
        server = _server(_graph(), graph_file)
        results = _learn_all_modes(server)
        for mode, resp in results.items():
            assert resp["recorded"] is False, (mode, resp)
            assert resp["error_code"] == "NO_DURABLE_BACKEND", (mode, resp)
            assert resp["reason"], (mode, resp)
            assert resp["persistence"] == "NONE", (mode, resp)


# ── Neo4j connector (spy) ────────────────────────────────────────────────────


class TestBackendWriteThrough:
    def test_every_mode_recorded_via_connector(self) -> None:
        g = _graph()
        spy = _SpyConnector()
        g._neo4j_connector = spy
        results = _learn_all_modes(_server(g, "neo4j://bolt://localhost:7690"))
        for mode, resp in results.items():
            assert resp["recorded"] is True, (mode, resp)
            assert resp["persistence"] == "neo4j", (mode, resp)
        assert "pp_1" in spy.saved_nodes
        assert "durable_entity" in spy.saved_nodes

    def test_connector_failure_is_not_recorded(self) -> None:
        g = _graph()
        g._neo4j_connector = _FailingConnector()
        results = _learn_all_modes(_server(g, "neo4j://bolt://localhost:7690"))
        for mode, resp in results.items():
            assert resp["recorded"] is False, (mode, resp)
            assert resp["error_code"] == "SAVE_FAILED", (mode, resp)


# ── JSON file: learn -> reload in a new process ─────────────────────────────

_RELOAD = (
    "import json,sys\n"
    "from graqle.core.graph import Graqle\n"
    "g = Graqle.from_json(sys.argv[1])\n"
    "print(json.dumps(sorted(g.nodes.keys())))\n"
)


class TestJsonFileRoundTrip:
    def test_learn_survives_reload_in_new_process(self, tmp_path) -> None:
        path = tmp_path / "graqle.json"
        g = _graph()
        g.to_json(str(path))
        g = Graqle.from_json(str(path))
        results = _learn_all_modes(_server(g, str(path)))
        for mode, resp in results.items():
            assert resp["recorded"] is True, (mode, resp)
            assert resp["persistence"] == "OK", (mode, resp)
        out = subprocess.run(
            [sys.executable, "-c", _RELOAD, str(path)],
            capture_output=True, text=True, check=True,
        ).stdout
        ids = json.loads(out.strip().splitlines()[-1])
        assert "durable_entity" in ids
        assert "pp_1" in ids
        assert any(i.startswith("knowledge_technical_") for i in ids)
        assert any(i.startswith("lesson_") for i in ids)


# ── Neo4j scratch CE (live) ──────────────────────────────────────────────────

_SCRATCH_URI = os.environ.get("GRAQLE_TEST_NEO4J_CE_URI", "")
_SCRATCH_PASSWORD = os.environ.get("NEO4J_PASSWORD", "")

_RELOAD_NEO4J = (
    "import json,sys\n"
    "from graqle.connectors.neo4j import Neo4jConnector\n"
    "c = Neo4jConnector(uri=sys.argv[1], username='neo4j', password=sys.argv[2])\n"
    "nodes, _ = c.load()\n"
    "print(json.dumps(sorted(nodes.keys())))\n"
)


@pytest.mark.integration
class TestNeo4jScratchRoundTrip:
    def test_learn_survives_reload_in_new_process(self) -> None:
        parsed = urlparse(_SCRATCH_URI)
        if not _SCRATCH_URI or parsed.port in (None, 7687):
            skip_no_live_neo4j("GRAQLE_TEST_NEO4J_CE_URI unset or shared 7687")
        try:
            socket.create_connection((parsed.hostname, parsed.port), timeout=2).close()
        except OSError:
            skip_no_live_neo4j("scratch Neo4j CE not reachable")
        from graqle.connectors.neo4j import Neo4jConnector

        g = _graph()
        g._neo4j_connector = Neo4jConnector(
            uri=_SCRATCH_URI, username="neo4j", password=_SCRATCH_PASSWORD,
        )
        resp = json.loads(asyncio.run(_server(g, f"neo4j://{_SCRATCH_URI}")
                                      ._handle_learn_entity(
            {"entity_id": "learn01_live_entity", "description": "live"})))
        assert resp["recorded"] is True, resp
        assert resp["persistence"] == "neo4j", resp
        out = subprocess.run(
            [sys.executable, "-c", _RELOAD_NEO4J, _SCRATCH_URI, _SCRATCH_PASSWORD],
            capture_output=True, text=True, check=True,
        ).stdout
        assert "learn01_live_entity" in json.loads(out.strip().splitlines()[-1])
