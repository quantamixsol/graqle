"""CR-DOG-05 live proof against a SCRATCH Neo4j Community Edition server.

ALWAYS-3: exercises the REAL ``Neo4jConnector.load()`` with
``strip_embedding`` and the REAL ``load_embeddings_for_nodes`` Cypher query.
CI has no Neo4j, so this SKIPs there; a skip is not a pass.

Safety: this module WIPES the database it connects to. It therefore connects
only to ``GRAQLE_TEST_NEO4J_CE_URI`` (default ``bolt://localhost:7690``),
refuses port 7687 (the shared DBMS) and refuses any non-community server.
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


def _scratch_or_skip(strip_embedding: bool) -> Neo4jConnector:
    if urlparse(CE_URI).port == SHARED_PORT:
        pytest.fail(f"refusing {CE_URI}: port {SHARED_PORT} is the shared DBMS")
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
    if editions != {"community"}:
        driver.close()
        pytest.skip(f"{CE_URI} is not a scratch Community Edition server; not wiping it")
    conn = Neo4jConnector(
        uri=CE_URI, username="neo4j", password=CE_PASSWORD, database="neo4j",
        strip_embedding=strip_embedding,
    )
    conn._driver = driver
    return conn


def _seed(conn: Neo4jConnector) -> None:
    with conn._get_driver().session(database="neo4j") as s:
        s.run("MATCH (n) DETACH DELETE n")
        s.run("MERGE (n:CogniNode {id:'a'}) SET n.label='A', n.type='Entity', "
              "n.embedding=[0.5, 0.25], n.lang='py'")
        s.run("MERGE (n:CogniNode {id:'b'}) SET n.label='B', n.type='Entity', n.lang='py'")
        s.run("MERGE (n:CogniNode {id:'c'}) SET n.label='C', n.type='Entity', "
              "n.embedding=[0.75, 1.0]")


@pytest.fixture
def ce_off() -> Any:
    conn = _scratch_or_skip(strip_embedding=False)
    _seed(conn)
    yield conn
    conn._get_driver().close()


@pytest.fixture
def ce_on() -> Any:
    conn = _scratch_or_skip(strip_embedding=True)
    _seed(conn)
    yield conn
    conn._get_driver().close()


def _embeddings(nodes: dict[str, Any]) -> dict[str, Any]:
    return {nid: (n.get("properties") or {}).get("embedding") for nid, n in nodes.items()}


def test_flag_off_load_keeps_embeddings(ce_off: Any) -> None:
    nodes, _ = ce_off.load()
    assert _embeddings(nodes) == {"a": [0.5, 0.25], "b": None, "c": [0.75, 1.0]}


def test_flag_on_load_strips_embeddings_and_keeps_other_properties(ce_on: Any) -> None:
    nodes, _ = ce_on.load()
    assert _embeddings(nodes) == {"a": None, "b": None, "c": None}
    assert nodes["a"]["properties"]["lang"] == "py"


def test_load_embeddings_for_nodes_filters_server_side(ce_on: Any) -> None:
    result = ce_on.load_embeddings_for_nodes(["a", "b"])
    assert result == {"a": [0.5, 0.25]}


def test_load_embeddings_for_nodes_empty_and_unknown(ce_on: Any) -> None:
    assert ce_on.load_embeddings_for_nodes([]) == {}
    assert ce_on.load_embeddings_for_nodes(["nope"]) == {}
