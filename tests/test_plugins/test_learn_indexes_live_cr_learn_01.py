"""CR-LEARN-01 B-7 live proof on the scratch Neo4j CE instance.

Runs only when GRAQLE_TEST_NEO4J_CE_URI is set (scratch DBMS, never the shared
one). Proves: the learn-path check issues no DDL and warns when the schema is
missing; the explicit create method then makes the check pass.
"""

from __future__ import annotations

import os
import socket
from urllib.parse import urlparse

import pytest

from graqle.connectors.neo4j import Neo4jConnector

from tests._neo4j_skip_guard import skip_no_live_neo4j

_URI = os.environ.get("GRAQLE_TEST_NEO4J_CE_URI")


@pytest.fixture(autouse=True)
def _scratch_only():
    """Skip (recorded, fail-closed) unless a non-7687 scratch URI is reachable."""
    parsed = urlparse(_URI or "")
    if not _URI or parsed.port in (None, 7687):
        skip_no_live_neo4j("GRAQLE_TEST_NEO4J_CE_URI unset or shared 7687")
    try:
        socket.create_connection((parsed.hostname, parsed.port), timeout=2).close()
    except OSError:
        skip_no_live_neo4j("scratch Neo4j CE not reachable")


def _drop_learn_schema(conn):
    with conn._get_driver().session(database=conn._database) as s:
        s.run("DROP CONSTRAINT cogninode_id IF EXISTS")
        s.run("DROP INDEX cogninode_entity_type IF EXISTS")


def _fresh():
    password = os.environ.get("NEO4J_PASSWORD")
    if not password:
        skip_no_live_neo4j("NEO4J_PASSWORD unset")
    conn = Neo4jConnector(
        uri=_URI,
        username=os.environ.get("NEO4J_USERNAME", "neo4j"),
        password=password,
        database="neo4j",
    )
    _drop_learn_schema(conn)
    return conn


def test_check_does_not_create_then_explicit_command_creates(caplog):
    conn = _fresh()
    try:
        with caplog.at_level("WARNING"):
            assert conn.ensure_learn_indexes() is False
        assert any("neo4j-learn-indexes" in r.getMessage() for r in caplog.records)
        # The check must not have created anything.
        assert conn.ensure_learn_indexes() is False

        conn.create_learn_indexes()
        conn._learn_indexes_ready = False
        assert conn.ensure_learn_indexes() is True
    finally:
        _drop_learn_schema(conn)
        conn.close()
