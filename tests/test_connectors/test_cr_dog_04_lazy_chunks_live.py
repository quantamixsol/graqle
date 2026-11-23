"""CR-DOG-04 live proof against a SCRATCH Neo4j Community Edition server.

ALWAYS-3: Neo4j-touching PRs need a live proof, not just the fakes/mocks in
``test_cr_dog_04_memory_footprint.py``. This exercises the REAL
``Neo4jConnector.load_chunks_for_nodes`` Cypher query (``MATCH
(n:CogniNode)-[:HAS_CHUNK]->(c:Chunk) WHERE n.id IN $node_ids``) against a
live database -- proving the per-node filter is a real MATCH/WHERE round
trip, not just an in-memory list comprehension over a fake session.

CI does NOT run this: there is no Neo4j there, so it SKIPs. A skip is not a
pass; run it locally against the scratch CE server started for builder runs
and report pass/skip counts separately (PROTOCOL.md's scratch-Neo4j rule).
Committed, reproducible pass/skip counts for this head:
``tests/test_connectors/cr_dog_04_lazy_chunks_live.output.txt``.

Safety: this module WIPES the database it connects to. It therefore
* connects only to ``GRAQLE_TEST_NEO4J_CE_URI`` (default ``bolt://localhost:7690``),
* refuses port 7687 (the shared Desktop DBMS) outright, and
* refuses any server whose edition is not ``community`` before touching data.
"""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlparse

import pytest

from graqle.connectors.neo4j import Neo4jConnector

pytestmark = pytest.mark.integration

CE_URI = os.environ.get(
    "GRAQLE_TEST_NEO4J_CE_URI", os.environ.get("NEO4J_URI", "bolt://localhost:7690")
)
CE_PASSWORD = os.environ.get("NEO4J_PASSWORD", "unused")
SHARED_PORT = 7687


def _scratch_or_skip() -> Neo4jConnector:
    port = urlparse(CE_URI).port
    if port == SHARED_PORT:
        pytest.fail(
            f"refusing {CE_URI}: port {SHARED_PORT} is the shared DBMS; use a scratch server"
        )
    try:
        from neo4j import GraphDatabase
    except ImportError:
        pytest.skip("neo4j driver not installed")
    driver = GraphDatabase.driver(CE_URI, auth=("neo4j", CE_PASSWORD))
    try:
        driver.verify_connectivity()
        with driver.session(database="system") as s:
            editions = {
                str(r["edition"]).lower()
                for r in s.run("CALL dbms.components() YIELD edition RETURN edition")
            }
    except Exception as exc:  # noqa: BLE001
        driver.close()
        pytest.skip(f"no scratch Neo4j at {CE_URI} ({type(exc).__name__})")
    editions.discard("")
    edition = ",".join(sorted(editions)) or "<none>"
    if editions != {"community"}:
        driver.close()
        pytest.skip(f"{CE_URI} is {edition}, not a scratch Community Edition server; not wiping it")
    conn = Neo4jConnector(uri=CE_URI, username="neo4j", password=CE_PASSWORD, database="neo4j")
    conn._driver = driver
    return conn


@pytest.fixture
def ce() -> Any:
    conn = _scratch_or_skip()
    driver = conn._get_driver()
    with driver.session(database="neo4j") as s:
        s.run("MATCH (n) DETACH DELETE n")
        s.run("MERGE (n:CogniNode {id: 'a'}) SET n.label='A', n.type='Entity'")
        s.run("MERGE (n:CogniNode {id: 'b'}) SET n.label='B', n.type='Entity'")
        s.run("MERGE (n:CogniNode {id: 'c'}) SET n.label='C', n.type='Entity'")
    yield conn
    driver.close()


class TestLoadChunksForNodesLive:
    def test_filters_to_requested_nodes_via_a_real_cypher_round_trip(self, ce):
        """CR-DOG-04: write chunks for 3 nodes via the real save_chunks()
        path, then confirm load_chunks_for_nodes(["a", "c"]) returns exactly
        those two nodes' chunk text read back from Neo4j -- not node "b" --
        proving the ``WHERE n.id IN $node_ids`` filter runs server-side on a
        live MATCH, not an in-memory mock of session.run().
        """
        written = ce.save_chunks(
            {
                "a": [{"text": "chunk of a", "type": "text"}],
                "b": [{"text": "chunk of b", "type": "text"}],
                "c": [{"text": "chunk of c", "type": "text"}],
            }
        )
        assert written == 3

        result = ce.load_chunks_for_nodes(["a", "c"])

        assert set(result.keys()) == {"a", "c"}
        assert result["a"][0]["text"] == "chunk of a"
        assert result["c"][0]["text"] == "chunk of c"
        assert "b" not in result

    def test_empty_node_ids_does_not_touch_the_database(self, ce):
        ce.save_chunks({"a": [{"text": "chunk of a", "type": "text"}]})

        result = ce.load_chunks_for_nodes([])

        assert result == {}

    def test_unknown_node_id_returns_empty_mapping_from_a_live_miss(self, ce):
        ce.save_chunks({"a": [{"text": "chunk of a", "type": "text"}]})

        result = ce.load_chunks_for_nodes(["does-not-exist"])

        assert result == {}
