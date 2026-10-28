"""CR-DOG-04 — cut the GraQle MCP server's memory footprint.

Two independent, measured root causes of the dogfood RAM growth
(coordination/logs/2026-10-07, control room evidence):

1. ``semantic_auto_connect``/``_get_embedding_engine`` always used the
   "auto" fallback chain regardless of ``embeddings.backend`` — a
   transient Bedrock failure silently dropped to the local
   sentence-transformers tier, permanently pulling torch into a
   long-lived MCP server process. Measured one-shot cost: +702.8MB
   private bytes (torch + sentence-transformers resident forever after).
2. ``Graqle.from_neo4j()`` eagerly called ``connector.load_chunks()`` for
   *every* node at boot, regardless of whether anything in the live
   query path reads ``node.properties["chunks"]``. For a Neo4j-backed
   graph using chunk-level semantic activation, CypherActivation queries
   the Neo4j vector index directly and never reads that property.
   Measured one-shot cost on the 77,270-node / 252,802-edge SDK graph:
   +3,723.6MB private bytes for 77,078 nodes carrying 12,648,391 chars
   of chunk text that the live reasoning path never touches.

These tests pin both fixes with fakes/mocks -- no live Neo4j, no real
Bedrock/sentence-transformers call, and no tests/ suite ever imports
torch as a result of running them.

The +702.8MB / +3.7GB (+3,723.6MB) figures above are produced by
``scripts/cr_dog_04_measure_memory.py`` against this project's own
``graqle.yaml``-configured Neo4j graph (77,270 nodes / 252,802 edges,
77,078 of them carrying chunk text). The committed, reproducible run
output for these two figures is
``scripts/cr_dog_04_measure_memory.baseline.round4.output.txt`` --
retained as a historical artefact, since a later fix (round-6, a
different legacy Neo4j property unrelated to this PR's ``chunks``/
``_auto_load_chunks()`` scope) changed the measured flag-OFF value on
later heads; the current head's flag-OFF run is
``scripts/cr_dog_04_measure_memory.baseline.output.txt``. The
live round trip for the new ``load_chunks_for_nodes`` Cypher query itself
(not the memory measurement) is covered separately by
``tests/test_connectors/test_cr_dog_04_lazy_chunks_live.py`` against a
scratch Neo4j CE server.

AC-3 (round-4): running the same script with ``--lazy-chunks`` now shows
**zero** chunk text resident in memory (``nodes_with_chunks_resident_in_memory=0``,
``total_chunk_text_chars_resident_in_memory=0`` -- down from this PR's own
round-3 figure of 73,963 nodes / 99,379,795 chars, committed verbatim as
``scripts/cr_dog_04_measure_memory.lazy_chunks.round3.output.txt`` -- see
``scripts/cr_dog_04_measure_memory.lazy_chunks.output.txt`` for the current
round-4 (0/0) result. Two root
causes, both fixed:

1. A legacy ``chunks`` property already present directly on some
   CogniNode records (outside the dedicated ``:Chunk`` node model
   ``load_chunks()``/``load_chunks_for_nodes()`` query against) was not
   stripped by ``Neo4jConnector.load()``'s ``properties(n)`` read. Fixed
   by adding ``chunks`` to the same key-exclusion list ``load()`` already
   uses for ``id``/``label``/``entity_type``/``description``/``type``
   (symmetric with ``save()``, which already excludes it) -- see
   ``tests/test_connectors/test_neo4j_enhanced.py::TestNeo4jLoad::test_load_strips_legacy_chunks_property_from_raw_properties``.
2. ``Graqle.__init__`` unconditionally called ``_auto_load_chunks()``,
   whose T3 tier synthesizes a chunk from any node's description (>30
   chars) lacking a ``chunks`` property -- regardless of ``lazy_chunks``.
   On this graph nearly every node has a long description, so T3 alone
   resident-loaded synthesized chunk text for ~96% of nodes even with the
   flag on. Fixed by making ``_auto_load_chunks()`` a no-op when
   ``graph.lazy_chunks`` is True -- see
   ``test_flag_on_skips_description_synthesized_chunks_too`` below.

This also fixes M-1: ``ensure_chunks_loaded()`` is now called from the two
real production call sites that read ``node.properties["chunks"]`` after
activation -- ``Graqle.areason()`` and ``Graqle.areason_stream()``.

ALWAYS-9 (flag-OFF byte-identical): the round-4 ``Neo4jConnector.load()``
fix strips the legacy ``chunks`` property unconditionally (``load()`` has
no ``lazy_chunks`` parameter), so it also runs on the default
``lazy_chunks=False`` path. Re-running the baseline script (no flag) on
this head measures the SAME ``nodes_with_chunks_resident_in_memory=77078``
and ``total_chunk_text_chars_resident_in_memory=12648391`` as the round-3
run -- see the NOTE appended to ``cr_dog_04_measure_memory.baseline.output.txt``.
This is measured evidence, not an inference from reading the code, that
``connector.load_chunks()`` already supplies every one of those 77,078
nodes with the same chunk content on the real graph, so no node's
resident chunk text changed for the default path.

AC-3 (<=4096MB) is DEFERRED to CR-DOG-05, not met by this PR. Rounds 6-9
stripped a legacy raw ``embedding`` node property unconditionally in
``Neo4jConnector.load()`` to reach AC-3, but that strip broke ALWAYS-9
(flag-OFF byte-identical serialization): ``workflow/seed.py``'s
``to_runner_graph_dict()`` lifts ``props["embedding"]`` to a top-level key
for every ``from_neo4j()`` graph, and unlike ``chunks`` (re-populated by
``load_chunks()``), nothing re-populates a stripped ``embedding`` -- see the
Research Lead design note
``PROGRAMME/design_notes/CR-DOG-04-embedding-strip-byte-identical.md``.
Round-10 removes that strip; the current committed artefact
``scripts/cr_dog_04_measure_memory.lazy_chunks.output.txt`` now shows
``stage2_after_from_neo4j: private_mb=4188.2`` and
``ac3_target_4096mb_met=False`` on head 2b68c813 -- the residual cost is the
64,711/77,270 still-resident legacy ``embedding`` floats, which
``tests/test_connectors/test_neo4j_enhanced.py::TestNeo4jLoad::test_load_preserves_legacy_embedding_property_from_raw_properties``
now pins as preserved rather than stripped. CR-DOG-05 must gate any renewed
``embedding`` strip behind ``lazy_chunks`` instead of applying it
unconditionally, so the default path cannot regress ALWAYS-9 again.
"""

from __future__ import annotations

import sys
from typing import Any
from unittest.mock import MagicMock

import pytest

from graqle.backends.mock import MockBackend
from graqle.config.settings import GraqleConfig
from graqle.core.graph import Graqle
from graqle.core.node import CogniNode


# ───────────────────────── fakes shared by the connector-level tests ─────────────────────────


class _FakeRecord(dict):
    """Mimics a neo4j Record: dict-like with .get()."""


class _FakeResult(list):
    pass


class _FakeChunkSession:
    """Fake Neo4j session that filters HAS_CHUNK rows by the $node_ids param,
    the way the real Cypher `WHERE n.id IN $node_ids` would."""

    def __init__(self, all_chunk_rows: list[dict[str, Any]]) -> None:
        self._all_rows = all_chunk_rows
        self.run_calls: list[tuple[str, dict[str, Any]]] = []

    def run(self, query: str, **kwargs: Any) -> _FakeResult:
        self.run_calls.append((query, kwargs))
        if "HAS_CHUNK" not in query:
            return _FakeResult()
        node_ids = kwargs.get("node_ids")
        rows = self._all_rows
        if node_ids is not None:
            rows = [r for r in rows if r["node_id"] in node_ids]
        return _FakeResult(_FakeRecord(r) for r in rows)

    def __enter__(self) -> "_FakeChunkSession":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _FakeChunkDriver:
    def __init__(self, session: _FakeChunkSession) -> None:
        self._session = session

    def session(self, **kwargs: Any) -> _FakeChunkSession:
        return self._session


def _connector_with_fake_driver(all_chunk_rows: list[dict[str, Any]]):
    from graqle.connectors.neo4j import Neo4jConnector

    connector = Neo4jConnector(uri="bolt://unused", password="")
    session = _FakeChunkSession(all_chunk_rows)
    connector._driver = _FakeChunkDriver(session)  # bypass real connect
    connector._get_driver = lambda: connector._driver  # type: ignore[method-assign]
    return connector, session


_ALL_CHUNK_ROWS = [
    {"node_id": "a", "chunk_id": "a::0", "text": "chunk of a", "type": "text", "idx": 0},
    {"node_id": "b", "chunk_id": "b::0", "text": "chunk of b", "type": "text", "idx": 0},
]


class TestLoadChunksForNodes:
    """Neo4jConnector.load_chunks_for_nodes — the per-node lazy fetch primitive."""

    def test_empty_node_ids_is_a_noop_with_zero_driver_round_trips(self) -> None:
        connector, session = _connector_with_fake_driver(_ALL_CHUNK_ROWS)
        result = connector.load_chunks_for_nodes([])
        assert result == {}
        assert session.run_calls == []

    def test_filters_to_only_the_requested_nodes(self) -> None:
        connector, session = _connector_with_fake_driver(_ALL_CHUNK_ROWS)
        result = connector.load_chunks_for_nodes(["a"])
        assert list(result.keys()) == ["a"]
        assert result["a"][0]["text"] == "chunk of a"
        assert "b" not in result

    def test_passes_node_ids_as_a_query_parameter(self) -> None:
        connector, session = _connector_with_fake_driver(_ALL_CHUNK_ROWS)
        connector.load_chunks_for_nodes(["a", "b"])
        assert len(session.run_calls) == 1
        query, kwargs = session.run_calls[0]
        assert "IN $node_ids" in query
        assert kwargs["node_ids"] == ["a", "b"]

    def test_requesting_an_unknown_node_returns_an_empty_mapping(self) -> None:
        connector, _session = _connector_with_fake_driver(_ALL_CHUNK_ROWS)
        result = connector.load_chunks_for_nodes(["does-not-exist"])
        assert result == {}


# ───────────────────────── from_neo4j() + ensure_chunks_loaded() wiring ─────────────────────────


def _patched_neo4j_connector(monkeypatch, *, node_rows, chunk_rows):
    """Stub Neo4jConnector so from_neo4j() needs no live DB, and count calls
    to load_chunks()/load_chunks_for_nodes() so tests can assert on them.

    Deep-copies node_rows/chunk_rows on every call: Graqle.from_neo4j()
    passes each node's "properties" dict straight through to CogniNode by
    reference (no copy), so mutating it in one test (e.g. attaching
    "chunks") would otherwise leak into every later test that reuses the
    same fixture dict.
    """
    import copy

    from graqle.connectors import neo4j as neo4j_mod

    node_rows = copy.deepcopy(node_rows)
    chunk_rows = copy.deepcopy(chunk_rows)
    calls = {"load_chunks": 0, "load_chunks_for_nodes": []}

    monkeypatch.setattr(neo4j_mod.Neo4jConnector, "__init__", lambda self, **kw: None)
    monkeypatch.setattr(neo4j_mod.Neo4jConnector, "load", lambda self: (node_rows, {}))

    def _load_chunks(self):
        calls["load_chunks"] += 1
        return copy.deepcopy(chunk_rows)

    def _load_chunks_for_nodes(self, node_ids):
        calls["load_chunks_for_nodes"].append(list(node_ids))
        return {nid: copy.deepcopy(chunk_rows[nid]) for nid in node_ids if nid in chunk_rows}

    monkeypatch.setattr(neo4j_mod.Neo4jConnector, "load_chunks", _load_chunks)
    monkeypatch.setattr(neo4j_mod.Neo4jConnector, "load_chunks_for_nodes", _load_chunks_for_nodes)
    return calls


_NODE_ROWS = {
    "a": {"id": "a", "label": "A", "type": "Entity", "properties": {}},
    "b": {"id": "b", "label": "B", "type": "Entity", "properties": {}},
}
_CHUNK_ROWS = {
    "a": [{"text": "chunk a", "type": "text"}],
    "b": [{"text": "chunk b", "type": "text"}],
}


class TestFromNeo4jLazyChunksFlag:
    def test_flag_off_by_default_is_byte_identical_to_current_eager_behaviour(
        self, monkeypatch
    ) -> None:
        calls = _patched_neo4j_connector(monkeypatch, node_rows=_NODE_ROWS, chunk_rows=_CHUNK_ROWS)
        cfg = GraqleConfig.default()
        assert cfg.graph.lazy_chunks is False  # default

        graph = Graqle.from_neo4j(uri="bolt://stub:7687", config=cfg)

        assert calls["load_chunks"] == 1
        assert calls["load_chunks_for_nodes"] == []
        assert graph.nodes["a"].properties["chunks"] == [{"text": "chunk a", "type": "text"}]
        assert graph.nodes["b"].properties["chunks"] == [{"text": "chunk b", "type": "text"}]

    def test_flag_on_skips_the_eager_all_node_chunk_load(self, monkeypatch) -> None:
        calls = _patched_neo4j_connector(monkeypatch, node_rows=_NODE_ROWS, chunk_rows=_CHUNK_ROWS)
        cfg = GraqleConfig.default()
        cfg.graph.lazy_chunks = True

        graph = Graqle.from_neo4j(uri="bolt://stub:7687", config=cfg)

        assert calls["load_chunks"] == 0, "lazy_chunks=True must not call load_chunks() at boot"
        assert "chunks" not in graph.nodes["a"].properties
        assert "chunks" not in graph.nodes["b"].properties

    def test_flag_on_skips_description_synthesized_chunks_too(self, monkeypatch) -> None:
        """CR-DOG-04 PR #389 round-4 (B-1 continuation): Graqle.__init__
        unconditionally calls _auto_load_chunks(), whose T3 tier
        synthesizes a chunk from any node's description (>30 chars) that
        has no pre-existing ``chunks`` property -- regardless of
        lazy_chunks. On the SDK's own graph, nearly every node has a long,
        human-written description, so this synthesis alone resident-loaded
        chunk text for ~96% of nodes even with lazy_chunks=True, defeating
        the flag. A node with a long description must get NO chunks at
        all when lazy_chunks=True.
        """
        long_desc = "x" * 200
        node_rows = {
            "a": {
                "id": "a", "label": "A", "type": "Entity",
                "description": long_desc, "properties": {},
            },
        }
        calls = _patched_neo4j_connector(monkeypatch, node_rows=node_rows, chunk_rows={})
        cfg = GraqleConfig.default()
        cfg.graph.lazy_chunks = True

        graph = Graqle.from_neo4j(uri="bolt://stub:7687", config=cfg)

        assert "chunks" not in graph.nodes["a"].properties, (
            "lazy_chunks=True must not synthesize a chunk from the node's "
            "description either -- only ensure_chunks_loaded() may populate "
            "node.properties['chunks'] in this mode"
        )
        assert calls["load_chunks"] == 0


class TestEnsureChunksLoaded:
    def test_noop_when_lazy_chunks_is_off(self, monkeypatch) -> None:
        calls = _patched_neo4j_connector(monkeypatch, node_rows=_NODE_ROWS, chunk_rows=_CHUNK_ROWS)
        cfg = GraqleConfig.default()
        graph = Graqle.from_neo4j(uri="bolt://stub:7687", config=cfg)

        fetched = graph.ensure_chunks_loaded(["a", "b"])

        assert fetched == 0
        assert calls["load_chunks_for_nodes"] == []

    def test_fetches_only_the_requested_nodes_when_lazy_chunks_is_on(self, monkeypatch) -> None:
        calls = _patched_neo4j_connector(monkeypatch, node_rows=_NODE_ROWS, chunk_rows=_CHUNK_ROWS)
        cfg = GraqleConfig.default()
        cfg.graph.lazy_chunks = True
        graph = Graqle.from_neo4j(uri="bolt://stub:7687", config=cfg)

        fetched = graph.ensure_chunks_loaded(["a"])

        assert fetched == 1
        assert calls["load_chunks_for_nodes"] == [["a"]]
        assert graph.nodes["a"].properties["chunks"] == [{"text": "chunk a", "type": "text"}]
        assert "chunks" not in graph.nodes["b"].properties

    def test_skips_nodes_that_already_have_chunks_loaded(self, monkeypatch) -> None:
        calls = _patched_neo4j_connector(monkeypatch, node_rows=_NODE_ROWS, chunk_rows=_CHUNK_ROWS)
        cfg = GraqleConfig.default()
        cfg.graph.lazy_chunks = True
        graph = Graqle.from_neo4j(uri="bolt://stub:7687", config=cfg)

        graph.ensure_chunks_loaded(["a"])
        second_fetched = graph.ensure_chunks_loaded(["a"])

        assert second_fetched == 0
        assert calls["load_chunks_for_nodes"] == [["a"]], "node 'a' must not be re-fetched"

    def test_noop_without_a_live_neo4j_connector(self) -> None:
        graph = Graqle(nodes={"a": CogniNode(id="a", label="A")}, edges={})
        graph.config.graph.lazy_chunks = True
        assert getattr(graph, "_neo4j_connector", None) is None

        fetched = graph.ensure_chunks_loaded(["a"])

        assert fetched == 0

    def test_noop_on_empty_or_none_node_ids(self, monkeypatch) -> None:
        calls = _patched_neo4j_connector(monkeypatch, node_rows=_NODE_ROWS, chunk_rows=_CHUNK_ROWS)
        cfg = GraqleConfig.default()
        cfg.graph.lazy_chunks = True
        graph = Graqle.from_neo4j(uri="bolt://stub:7687", config=cfg)

        assert graph.ensure_chunks_loaded([]) == 0
        assert graph.ensure_chunks_loaded(None) == 0
        assert calls["load_chunks_for_nodes"] == []

    def test_connector_failure_degrades_to_zero_instead_of_raising(self, monkeypatch) -> None:
        _patched_neo4j_connector(monkeypatch, node_rows=_NODE_ROWS, chunk_rows=_CHUNK_ROWS)
        cfg = GraqleConfig.default()
        cfg.graph.lazy_chunks = True
        graph = Graqle.from_neo4j(uri="bolt://stub:7687", config=cfg)

        def _boom(self, node_ids):
            raise RuntimeError("Neo4j unreachable (simulated)")

        monkeypatch.setattr(
            type(graph._neo4j_connector), "load_chunks_for_nodes", _boom
        )

        fetched = graph.ensure_chunks_loaded(["a"])

        assert fetched == 0
        assert "chunks" not in graph.nodes["a"].properties


# ───────────────────────── semantic_auto_connect / torch-avoidance ─────────────────────────


class TestSemanticAutoConnectRespectsConfiguredEmbeddingsBackend:
    def test_auto_narrows_to_bedrock_when_backend_is_configured_bedrock(
        self, sample_graph, monkeypatch
    ) -> None:
        sample_graph.config.embeddings.backend = "bedrock"
        seen_methods: list[str] = []

        def _spy(self, method="auto"):
            seen_methods.append(method)
            return None  # keyword fallback -- avoids any real network call

        monkeypatch.setattr(Graqle, "_get_embedding_engine", _spy)

        sample_graph.semantic_auto_connect(["n1"], method="auto")

        assert seen_methods == ["bedrock"], (
            "a Bedrock-configured graph must never reach the 'auto' fallback "
            "chain, or a transient Bedrock failure silently imports torch"
        )

    def test_auto_stays_auto_when_backend_is_local(self, sample_graph, monkeypatch) -> None:
        assert sample_graph.config.embeddings.backend == "local"  # default
        seen_methods: list[str] = []

        def _spy(self, method="auto"):
            seen_methods.append(method)
            return None

        monkeypatch.setattr(Graqle, "_get_embedding_engine", _spy)

        sample_graph.semantic_auto_connect(["n1"], method="auto")

        assert seen_methods == ["auto"]

    def test_explicit_method_is_never_overridden_by_config(
        self, sample_graph, monkeypatch
    ) -> None:
        sample_graph.config.embeddings.backend = "bedrock"
        seen_methods: list[str] = []

        def _spy(self, method="auto"):
            seen_methods.append(method)
            return None

        monkeypatch.setattr(Graqle, "_get_embedding_engine", _spy)

        sample_graph.semantic_auto_connect(["n1"], method="transformers")

        assert seen_methods == ["transformers"]

    def test_bedrock_configured_fallback_never_imports_torch_or_sentence_transformers(
        self, sample_graph, monkeypatch
    ) -> None:
        """End-to-end (within this process): simulate Bedrock being entirely
        unreachable and confirm the configured-bedrock path returns the
        keyword fallback (None) instead of reaching for sentence-transformers.
        """
        sample_graph.config.embeddings.backend = "bedrock"

        def _boom_titan(*a, **kw):
            raise RuntimeError("Bedrock unreachable (simulated)")

        import graqle.activation.embeddings as emb_mod

        monkeypatch.setattr(emb_mod, "TitanV2Engine", _boom_titan)

        # Force a clean slate regardless of what earlier tests in this
        # session already imported, so the assertion below is unconditional
        # (a prior conditional skip made it a no-op whenever torch/
        # sentence_transformers were already resident -- reviewer M-1).
        monkeypatch.delitem(sys.modules, "torch", raising=False)
        monkeypatch.delitem(sys.modules, "sentence_transformers", raising=False)

        engine = sample_graph._get_embedding_engine(
            "bedrock" if sample_graph.config.embeddings.backend == "bedrock" else "auto"
        )

        assert engine is None, "bedrock-only method must return None, not fall through to tier 2"
        assert "torch" not in sys.modules, (
            "bedrock-only method must not import torch even after it was removed "
            "from sys.modules to simulate a never-imported process"
        )
        assert "sentence_transformers" not in sys.modules, (
            "bedrock-only method must not import sentence_transformers even after it "
            "was removed from sys.modules to simulate a never-imported process"
        )


# ───────────────────────── ensure_chunks_loaded() wired into reasoning (M-1) ─────────────────────────


class TestEnsureChunksLoadedWiredIntoReasoning:
    """CR-DOG-04 PR #389 round-4 (M-1): ensure_chunks_loaded() must be called
    from a real production path, not just exercised by TestEnsureChunksLoaded
    above. areason()/areason_stream() read node.properties["chunks"] for every
    activated node (the G1 redaction loop); with lazy_chunks=True that
    property is never populated otherwise, so without this wiring every
    reasoning call would silently reason over empty chunk text forever.
    """

    @pytest.mark.asyncio
    async def test_areason_calls_ensure_chunks_loaded_with_the_activated_node_ids(
        self, sample_graph, monkeypatch
    ) -> None:
        calls: list[list[str]] = []
        original = Graqle.ensure_chunks_loaded

        def _spy(self, node_ids):
            calls.append(list(node_ids))
            return original(self, node_ids)

        monkeypatch.setattr(Graqle, "ensure_chunks_loaded", _spy)

        backend = MockBackend(response="Synthesized answer. Confidence: 85%")
        sample_graph.set_default_backend(backend)

        await sample_graph.areason(
            "test query", node_ids=["n1", "n2"], max_rounds=1, strategy="full",
        )

        assert calls == [["n1", "n2"]]

    @pytest.mark.asyncio
    async def test_areason_stream_calls_ensure_chunks_loaded_with_the_activated_node_ids(
        self, sample_graph, monkeypatch
    ) -> None:
        calls: list[list[str]] = []
        original = Graqle.ensure_chunks_loaded

        def _spy(self, node_ids):
            calls.append(list(node_ids))
            return original(self, node_ids)

        monkeypatch.setattr(Graqle, "ensure_chunks_loaded", _spy)

        backend = MockBackend(response="Synthesized answer. Confidence: 85%")
        sample_graph.set_default_backend(backend)

        async for _chunk in sample_graph.areason_stream(
            "test query", node_ids=["n1", "n2"], max_rounds=1, strategy="full",
        ):
            pass

        assert calls == [["n1", "n2"]]

    @pytest.mark.asyncio
    async def test_areason_fetches_lazy_chunk_text_before_the_redaction_gate_reads_it(
        self, monkeypatch
    ) -> None:
        """End-to-end: a Neo4j-backed graph with lazy_chunks=True has NO
        chunk text resident after from_neo4j(); areason() must populate it
        for the activated nodes before the G1 redaction loop runs, or the
        redaction/reasoning path silently sees empty chunk text forever.
        """
        import copy

        from graqle.connectors import neo4j as neo4j_mod

        node_rows = {
            "a": {"id": "a", "label": "A", "type": "Entity", "properties": {}},
        }
        chunk_rows = {"a": [{"text": "chunk a", "type": "text"}]}

        monkeypatch.setattr(neo4j_mod.Neo4jConnector, "__init__", lambda self, **kw: None)
        monkeypatch.setattr(
            neo4j_mod.Neo4jConnector, "load", lambda self: (copy.deepcopy(node_rows), {})
        )
        monkeypatch.setattr(
            neo4j_mod.Neo4jConnector,
            "load_chunks_for_nodes",
            lambda self, node_ids: {
                nid: copy.deepcopy(chunk_rows[nid]) for nid in node_ids if nid in chunk_rows
            },
        )

        cfg = GraqleConfig.default()
        cfg.graph.lazy_chunks = True
        graph = Graqle.from_neo4j(uri="bolt://stub:7687", config=cfg)
        assert "chunks" not in graph.nodes["a"].properties  # not yet loaded

        backend = MockBackend(response="Synthesized answer. Confidence: 85%")
        graph.set_default_backend(backend)

        await graph.areason("test query", node_ids=["a"], max_rounds=1, strategy="full")

        assert graph.nodes["a"].properties["chunks"] == [{"text": "chunk a", "type": "text"}]
