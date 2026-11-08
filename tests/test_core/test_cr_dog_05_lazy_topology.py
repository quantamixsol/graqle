"""CR-DOG-05 -- lazy-load graph topology (``graph.lazy_topology``).

With the flag on, ``Neo4jConnector.load()`` leaves the legacy raw ``embedding``
node property out of the resident graph; ``Graqle.fetch_embeddings_transient()``
returns it per node on demand without ever writing it back onto the resident
graph. Flag off is the previous behaviour.

These tests use a stateful fake Neo4j driver (no live DB). The measured peak
RSS evidence (AC-1) is produced by ``scripts/cr_dog_04_measure_memory.py
--lazy-topology`` and committed next to it.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from graqle.config.settings import GraqleConfig
from graqle.core.graph import Graqle
from graqle.workflow.seed import to_runner_graph_dict

_STORE: list[dict[str, Any]] = [
    {"id": "a", "label": "A", "type": "Service", "description": "node a",
     "properties": {"id": "a", "embedding": [0.1, 0.2], "lang": "py"}},
    {"id": "b", "label": "B", "type": "Service", "description": "node b",
     "properties": {"id": "b", "lang": "py"}},
    {"id": "c", "label": "C", "type": "Module", "description": "node c",
     "properties": {"id": "c", "embedding": [0.3, 0.4]}},
]


class _FakeSession:
    def __init__(self, owner: "_FakeDriver") -> None:
        self._owner = owner

    def run(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
        self._owner.queries.append((query, kwargs))
        if self._owner.fail_embeddings and "n.embedding" in query:
            raise RuntimeError("neo4j down")
        if "n.embedding IS NOT NULL" in query:
            ids = kwargs["node_ids"]
            return [
                {"node_id": n["id"], "embedding": n["properties"]["embedding"]}
                for n in _STORE
                if n["id"] in ids and n["properties"].get("embedding") is not None
            ]
        if "HAS_CHUNK" in query or "-[r]->" in query:
            return []
        return [copy.deepcopy(n) for n in _STORE]

    def __enter__(self) -> "_FakeSession":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _FakeDriver:
    def __init__(self) -> None:
        self.queries: list[tuple[str, dict[str, Any]]] = []
        self.fail_embeddings = False

    def session(self, **kwargs: Any) -> _FakeSession:
        return _FakeSession(self)


@pytest.fixture
def driver(monkeypatch: pytest.MonkeyPatch) -> _FakeDriver:
    from graqle.connectors import neo4j as neo4j_mod

    fake = _FakeDriver()
    monkeypatch.setattr(neo4j_mod.Neo4jConnector, "_get_driver", lambda self: fake)
    return fake


def _load(lazy_topology: bool) -> Graqle:
    cfg = GraqleConfig.default()
    cfg.graph.lazy_topology = lazy_topology
    return Graqle.from_neo4j(uri="bolt://unused", password="", config=cfg)


def _embeddings(graph: Graqle) -> dict[str, Any]:
    return {nid: n.properties.get("embedding") for nid, n in graph.nodes.items()}


def test_flag_defaults_to_off() -> None:
    assert GraqleConfig.default().graph.lazy_topology is False


def test_flag_off_keeps_embeddings_resident(driver: _FakeDriver) -> None:
    graph = _load(False)
    assert _embeddings(graph) == {"a": [0.1, 0.2], "b": None, "c": [0.3, 0.4]}


def test_flag_on_strips_embeddings_from_resident_topology(driver: _FakeDriver) -> None:
    graph = _load(True)
    assert _embeddings(graph) == {"a": None, "b": None, "c": None}
    # Everything else is untouched.
    assert graph.nodes["a"].properties["lang"] == "py"
    assert set(graph.nodes) == {"a", "b", "c"}


def test_fetch_embeddings_returns_requested_nodes_only(driver: _FakeDriver) -> None:
    graph = _load(True)
    assert graph.fetch_embeddings_transient(["a", "b"]) == {"a": [0.1, 0.2]}


def test_fetch_embeddings_never_mutates_resident_graph(driver: _FakeDriver) -> None:
    """B1: the restore is transient; the resident graph stays stripped, also
    after a runner build and after graq_inspect."""
    graph = _load(True)
    graph.fetch_embeddings_transient(["a", "b", "c"])
    to_runner_graph_dict(graph)
    assert _embeddings(graph) == {"a": None, "b": None, "c": None}


def test_fetch_embeddings_noop_when_flag_off(driver: _FakeDriver) -> None:
    graph = _load(False)
    before = len(driver.queries)
    assert graph.fetch_embeddings_transient(["a", "b", "c"]) == {}
    assert len(driver.queries) == before


def test_fetch_embeddings_empty_is_noop(driver: _FakeDriver) -> None:
    graph = _load(True)
    before = len(driver.queries)
    assert graph.fetch_embeddings_transient([]) == {}
    assert len(driver.queries) == before


def test_connector_failure_fails_closed(driver: _FakeDriver) -> None:
    graph = _load(True)
    driver.fail_embeddings = True
    with pytest.raises(RuntimeError, match="neo4j down"):
        graph.fetch_embeddings_transient(["a"])
    with pytest.raises(RuntimeError, match="neo4j down"):
        to_runner_graph_dict(graph)


def test_runner_graph_dict_identical_flag_on_vs_off(driver: _FakeDriver) -> None:
    """Raw-dict consumers (ALWAYS-9) see the same payload with the flag on."""
    assert to_runner_graph_dict(_load(True)) == to_runner_graph_dict(_load(False))


def test_node_listing_only_embedding_differs_resident(driver: _FakeDriver) -> None:
    """The resident graph differs from flag-off in the embedding property and
    nothing else; every read path that surfaces properties restores it
    transiently (see the inspect / runner-dict identity tests)."""
    off, on = _load(False), _load(True)

    def shape(g: Graqle) -> dict[str, tuple[Any, ...]]:
        return {
            nid: (n.label, n.entity_type, n.description,
                  {k: v for k, v in n.properties.items() if k != "embedding"})
            for nid, n in g.nodes.items()
        }

    assert shape(on) == shape(off)
    assert any(n.properties.get("embedding") is not None for n in off.nodes.values())
    assert all(n.properties.get("embedding") is None for n in on.nodes.values())


def test_load_embeddings_for_nodes_empty_has_no_round_trip(driver: _FakeDriver) -> None:
    from graqle.connectors.neo4j import Neo4jConnector

    assert Neo4jConnector().load_embeddings_for_nodes([]) == {}
    assert driver.queries == []


def _server_for(graph: Graqle) -> Any:
    import threading

    from graqle.plugins.mcp_dev_server import KogniDevServer

    srv = KogniDevServer.__new__(KogniDevServer)
    srv.config_path = "graqle.yaml"
    srv.read_only = False
    srv._graph = graph
    srv._config = None
    srv._graph_file = "graqle.json"
    srv._graph_mtime = 9999999999.0  # prevent hot-reload
    srv._kg_load_lock = threading.Lock()
    srv._kg_loaded = threading.Event()
    srv._kg_load_error = None
    srv._kg_load_state = "LOADED"
    return srv


@pytest.mark.asyncio
@pytest.mark.parametrize("node_id", ["a", "b", "c"])
async def test_graq_inspect_node_identical_flag_on_vs_off(
    driver: _FakeDriver, node_id: str
) -> None:
    """AC-2: graq_inspect(node) output, embedding included, is unchanged."""
    import json

    off = json.loads(await _server_for(_load(False))._handle_inspect({"node_id": node_id}))
    lazy_graph = _load(True)
    on = json.loads(await _server_for(lazy_graph)._handle_inspect({"node_id": node_id}))
    assert on == off
    # B1: serving the request did not re-attach the embedding to the resident node.
    assert lazy_graph.nodes[node_id].properties.get("embedding") is None
    # The compared payload really carries the embedding where the store has one.
    expected = {n["id"]: n["properties"].get("embedding") for n in _STORE}[node_id]
    assert on["properties"].get("embedding") == expected


@pytest.mark.asyncio
async def test_graq_inspect_stats_identical_flag_on_vs_off(driver: _FakeDriver) -> None:
    import json

    off = json.loads(await _server_for(_load(False))._handle_inspect({"stats": True}))
    on = json.loads(await _server_for(_load(True))._handle_inspect({"stats": True}))
    assert on == off


@pytest.mark.asyncio
@pytest.mark.parametrize("level", ["minimal", "standard", "deep"])
async def test_graq_context_identical_flag_on_vs_off(
    driver: _FakeDriver, level: str
) -> None:
    """AC-2: graq_context output is unchanged."""
    import json

    args = {"task": "node a service", "level": level}
    off = json.loads(await _server_for(_load(False))._handle_context(dict(args)))
    on = json.loads(await _server_for(_load(True))._handle_context(dict(args)))
    assert on == off


class _RecordingBackend:
    """Deterministic backend that records every prompt it is asked to answer."""

    def __init__(self) -> None:
        from graqle.backends.mock import MockBackend

        self._inner = MockBackend(response="Answer from the graph. Confidence: 80%")
        self.prompts: list[str] = []

    async def generate(self, prompt: str, **kwargs: Any) -> Any:
        self.prompts.append(prompt)
        return await self._inner.generate(prompt, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


@pytest.mark.asyncio
async def test_graq_reason_identical_flag_on_vs_off(driver: _FakeDriver) -> None:
    """AC-2 (graq_reason): the real ``_handle_reason`` handler is driven with a
    recording backend; the prompts every agent receives and the answer envelope
    (minus timing/cost) are identical flag on vs off, and the resident graph
    stays stripped after serving the call."""
    import json

    async def run(lazy: bool) -> tuple[dict[str, Any], list[str], Graqle]:
        graph = _load(lazy)
        backend = _RecordingBackend()
        graph.set_default_backend(backend)
        srv = _server_for(graph)
        srv._get_governance = lambda: None
        out = json.loads(await srv._handle_reason({"question": "what does node a do?"}))
        return out, sorted(backend.prompts), graph

    off_out, off_prompts, _ = await run(False)
    on_out, on_prompts, lazy_graph = await run(True)

    assert off_prompts, "graq_reason made no backend call; test would be vacuous"
    assert on_prompts == off_prompts
    volatile = {"latency_ms", "cost_usd"}
    assert {k: v for k, v in on_out.items() if k not in volatile} == {
        k: v for k, v in off_out.items() if k not in volatile
    }
    assert on_out.get("error") is None
    assert all(n.properties.get("embedding") is None for n in lazy_graph.nodes.values())
