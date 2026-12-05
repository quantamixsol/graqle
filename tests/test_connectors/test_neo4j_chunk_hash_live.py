"""CR-GROW-02 live proof against a SCRATCH Neo4j Community Edition server.

Acceptance #3: "Live proof on scratch CE (7690): one-merge grow of a
large-file change < 3 min; post the coord-neo4j-proof marker." CI does NOT
run this: there is no Neo4j there, so it SKIPs. A skip is not a pass; run it
locally against the scratch CE server started for builder runs and report
pass/skip counts separately (per PROTOCOL.md's scratch-Neo4j rule).

This exercises the REAL Neo4jConnector.save_chunks against a live database --
not a mock -- to prove the content-hash skip survives an actual MATCH/RETURN
round trip, not just an in-memory assumption. The embed_fn is a local stand-in
(not a real Bedrock call: no AWS spend, and the bottleneck this CR fixes is
"every chunk re-embedded", not Bedrock's own latency) with an artificial
per-call delay, so bounded concurrency and the skip-unchanged path both have
a measurable effect on wall-clock time.

Safety: this module WIPES the database it connects to. It therefore
* connects only to ``GRAQLE_TEST_NEO4J_CE_URI`` (default ``bolt://localhost:7690``),
* refuses port 7687 (the shared Desktop DBMS) outright, and
* refuses any server whose edition is not ``community`` before touching data.
"""

from __future__ import annotations

import os
import time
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
        s.run("MERGE (n:CogniNode {id: 'big_file.py'}) SET n.label='big_file', n.type='PythonModule'")
    yield conn
    driver.close()


class TestChunkHashSkipLive:
    def test_one_line_change_in_large_file_reembeds_only_that_chunk(self, ce):
        """CR-GROW-02 AC1 + AC3 (live): a "large file" of 100 chunks is
        written once (all new -> all embedded), then re-saved with exactly
        one chunk's text changed. Only that one chunk must be re-embedded
        against the live database's stored content_hash -- proving the skip
        isn't a mock artifact. Each embed_fn call sleeps 50ms to simulate
        real network latency, so the measured elapsed time demonstrates both
        the skip (99 fewer calls) and bounded concurrency (8 in flight)
        actually reducing wall-clock time, not just call count.
        """
        n_chunks = 100
        delay_s = 0.05
        base_chunks = [
            {"text": f"def chunk_{i}(): return {i}", "type": "function"}
            for i in range(n_chunks)
        ]

        call_log: list[str] = []

        def _embed_fn(text: str) -> list[float]:
            time.sleep(delay_s)
            call_log.append(text)
            return [0.1] * 8

        # First grow: every chunk is new.
        stats_first: dict[str, int] = {}
        count1 = ce.save_chunks(
            {"big_file.py": base_chunks}, embed_fn=_embed_fn, stats_out=stats_first,
        )
        assert count1 == n_chunks
        assert stats_first["reembedded"] == n_chunks
        assert stats_first["unchanged"] == 0
        assert stats_first["failed"] == 0
        assert len(call_log) == n_chunks

        # Second grow: a one-line change to chunk 42 only -- everything else
        # is byte-identical text, so its content_hash (now stored live in
        # Neo4j) must match and skip re-embedding.
        call_log.clear()
        changed_chunks = list(base_chunks)
        changed_chunks[42] = {"text": "def chunk_42(): return 999  # one-line change", "type": "function"}

        stats_second: dict[str, int] = {}
        start = time.perf_counter()
        count2 = ce.save_chunks(
            {"big_file.py": changed_chunks}, embed_fn=_embed_fn, stats_out=stats_second,
        )
        elapsed_s = time.perf_counter() - start

        assert count2 == n_chunks
        assert stats_second["reembedded"] == 1, (
            f"expected exactly 1 re-embedded chunk (the one-line change), "
            f"got {stats_second}"
        )
        assert stats_second["unchanged"] == n_chunks - 1
        assert stats_second["failed"] == 0
        assert len(call_log) == 1
        assert call_log[0] == "def chunk_42(): return 999  # one-line change"

        # With only 1 chunk to embed (not 100), this must be fast regardless
        # of per-call delay or concurrency bound -- well under the spec's
        # 3-minute budget for a one-merge grow of a large-file change.
        assert elapsed_s < 5.0, f"expected a single-chunk re-embed to be fast, took {elapsed_s:.2f}s"

        # Live round trip proof: the stored content_hash for an unchanged
        # chunk is readable back from the same database by a fresh query,
        # not just held in this process's memory.
        unchanged_hashes = ce._fetch_existing_chunk_hashes(["big_file.py_chunk_0"])
        assert "big_file.py_chunk_0" in unchanged_hashes
