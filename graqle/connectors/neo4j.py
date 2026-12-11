"""Neo4j connector — production graph database integration.

Supports both read (load) and write (save) operations, plus vector search
on chunk embeddings for CypherActivation .
"""

# ── graqle:intelligence ──
# module: graqle.connectors.neo4j
# risk: LOW (impact radius: 0 modules)
# dependencies: __future__, logging, typing, base
# constraints: none
# ── /graqle:intelligence ──

from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from collections import defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Callable

from graqle.config.exceptions import ENV_FLAG
from graqle.connectors.base import BaseConnector

logger = logging.getLogger("graqle.connectors.neo4j")


_VALID_REL_TYPE_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")

# ── DAG-2026 CR-016 PR-016b ──────────────────────────────────────────────────
#: Closed allowlist of assurance edge properties ``save()`` passes through
#: (CR-016 §3.2). Flat primitives only. Edges without ``kind`` never use it,
#: so their Cypher is byte-identical to before (AC-1).
_ASSURANCE_EDGE_PROPS: tuple[str, ...] = (
    "kind",
    "strength",
    "scope_key",
    "asserted_at",
    "valid_from",
    "valid_until",
    "retracted_at",
    "prov_event_id",
    "resolution_status",
    "resolution_event_id",
    "contradiction_id",
)
#: Ordered kinds are created ONLY by Neo4jBatchPersister.persist_assurance_ops;
#: save() skips them (existing edges are left untouched, never re-written).
_ORDERED_EDGE_KINDS = frozenset({"SUPERSEDES", "CORRECTS"})
#: Same positive allowlist as graqle.assurance.settings (CR-012 AC-1).
_FLAG_TRUTHY = frozenset({"1", "true", "yes", "on"})
#: Write-once assurance node fields; save() never writes them on a node that
#: carries ``assurance_type``. Parity with graqle.ontology.assurance_ops is tested.
_ASSURANCE_WRITE_ONCE = ("assurance_type", "canonical_id", "scope_key", "valid_from", "asserted_at")
#: Properties only the assurance write path sets.
_ASSURANCE_RESERVED = frozenset(
    {
        "integrity_digest",
        "integrity_hmac_version",
        "supersedes_in",
        "supersedes_out",
        "corrects_in",
        "corrects_out",
        "assurance_filled_fields",
    }
)


def _sanitise_rel_type(name: Any) -> str:
    """Coerce an edge relationship label into a Cypher-identifier-safe rel type.

    CR-006b: Neo4j relationship types are interpolated directly into the Cypher
    string at save time so parallel typed edges (CALLS, DEFINES, IMPORTS, ...)
    are stored as distinct native relationships instead of all collapsing to
    ``:RELATED_TO``. To keep the interpolation safe:

    1. Coerce to ``str`` then upper-case.
    2. Replace spaces and hyphens with underscores.
    3. If the result still doesn't match ``[A-Z_][A-Z0-9_]*``, fall back to
       ``RELATED_TO`` — never trust untrusted input as a Cypher identifier.

    Empty / None / unknown shapes all sink to ``RELATED_TO`` so the migration
    never crashes and Cypher injection is impossible by construction.
    """
    if name is None:
        return "RELATED_TO"
    raw = str(name).strip().upper().replace(" ", "_").replace("-", "_")
    if not raw or not _VALID_REL_TYPE_RE.match(raw):
        # CR-006b security review MINOR: debug-log fallback so unexpected
        # shapes (Cypher-unsafe identifiers, injection payloads) are
        # observable in audit logs. The raw value is *not* logged at info
        # level to avoid leaking potentially adversarial content into
        # higher-priority log sinks.
        logger.debug(
            "rel-type fallback: %r -> RELATED_TO (not a Cypher identifier)",
            name,
        )
        return "RELATED_TO"
    return raw


def _batch_quarter_of(committed_at_iso: Any) -> str:
    """Derive the ``batch_quarter`` partition key (``"YYYY-Qn"``) from an ISO time.

    The quarter bucket is the C-P2-2 time-partition for the ``:CommittedBatch``
    index (ADR-RT-002 §4.4): bucketing by calendar quarter keeps the per-quarter
    index small as committed-batch volume grows past 10M, so anchor/time lookups
    scan one quarter rather than the whole label.

    Parsing is defensive — the value comes from a committed record's
    ``committed_at_iso`` (an ISO-8601 UTC string with a trailing ``Z``), but a
    malformed or missing value must never crash a persist (the partition key is
    an optimisation, not a correctness invariant). On any parse failure the
    record falls into the ``"unknown"`` bucket, which is still a valid, queryable
    partition.
    """
    if not committed_at_iso or not isinstance(committed_at_iso, str):
        return "unknown"
    try:
        # Accept the trailing-Z form (audit_log_v3._utc_now_iso) as well as a
        # plain offset; fromisoformat handles "+00:00" but not "Z" pre-3.11.
        normalised = committed_at_iso.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalised)
    except (ValueError, TypeError):
        return "unknown"
    quarter = (dt.month - 1) // 3 + 1
    return f"{dt.year}-Q{quarter}"


#: CR-GROW-02: substrings that identify a transient (retryable) embedding
#: backend error -- Bedrock/Titan throttling and transient model errors,
#: whether raised as a botocore ClientError or any other exception shape.
_TRANSIENT_EMBED_MARKERS: tuple[str, ...] = (
    "throttl",
    "modelerror",
    "serviceunavailable",
    "toomanyrequests",
    "timeout",
    "rate exceeded",
    "rate limit",
)


def _chunk_content_hash(text: str) -> str:
    """Stable content hash for a chunk's text (CR-GROW-02).

    Used to decide whether a chunk needs re-embedding: unchanged text keeps
    its existing Neo4j vector, so a one-line change to a large file re-embeds
    only the chunk(s) whose text actually changed, not every chunk of that
    file (the #377 incident this CR traces to).
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_transient_embed_error(exc: Exception) -> bool:
    """True if `exc` looks like a retryable embedding-backend error (CR-GROW-02).

    Matches Bedrock/Titan throttling and transient-model errors (botocore
    ClientError error codes, or any exception whose type/message names the
    condition) so retry+backoff targets only transient failures -- a
    non-transient error (bad input, auth failure, ...) fails immediately
    instead of wasting retries on something retrying can never fix.
    """
    code = ""
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = str(response.get("Error", {}).get("Code", ""))
    haystack = f"{type(exc).__name__} {code} {exc}".lower()
    return any(marker in haystack for marker in _TRANSIENT_EMBED_MARKERS)


def _embed_with_retry(
    embed_fn: Callable[[str], Any],
    text: str,
    max_retries: int,
    base_delay: float,
    sleep_fn: Callable[[float], None],
) -> Any:
    """Call `embed_fn(text)`, retrying transient errors with exponential backoff.

    Non-transient errors (per `_is_transient_embed_error`) are re-raised
    immediately, and a transient error is re-raised once `max_retries` is
    exhausted -- CR-GROW-02 required change 2 reserves retry+backoff for
    throttling/ModelError, and still fails a persistently-failing chunk
    closed (the caller counts it as failed; nothing is marked grown).
    """
    attempt = 0
    while True:
        try:
            return embed_fn(text)
        except Exception as exc:  # noqa: BLE001 -- re-raised below when not transient/exhausted
            if attempt >= max_retries or not _is_transient_embed_error(exc):
                raise
            sleep_fn(min(base_delay * (2 ** attempt), 8.0))
            attempt += 1


class Neo4jConnector(BaseConnector):
    """Load/save graph data from/to a Neo4j database.

    Requires: pip install graqle[neo4j]

    Supports:
    - Custom Cypher queries for flexible graph extraction
    - Batch write via UNWIND (nodes + edges)
    - Chunk storage with :HAS_CHUNK relationships
    - Vector index creation and cosine similarity search
    """

    def __init__(
        self,
        uri: str = "bolt://localhost:7687",
        username: str = "neo4j",
        password: str = "",
        database: str = "neo4j",
        node_query: str | None = None,
        edge_query: str | None = None,
        vector_index_name: str = "cogni_chunk_embedding_index",
        embedding_dimension: int = 1024,
        strip_embedding: bool = False,
        strip_chunks: bool = False,
    ) -> None:
        # M-4: when True (graph.lazy_chunks), load() drops the legacy raw
        # `chunks` node property; chunks come from ensure_chunks_loaded().
        # Default False = legacy property kept, byte-identical.
        self._strip_chunks = strip_chunks
        # CR-DOG-05: when True, load() leaves the legacy raw `embedding`
        # node property out of the resident topology; it is fetched on
        # demand via load_embeddings_for_nodes(). Default False = the
        # previous behaviour, byte-identical.
        self._strip_embedding = strip_embedding
        self._uri = uri
        self._username = username
        self._password = password
        self._database = database
        self._driver = None
        self._vector_index_name = vector_index_name
        self._embedding_dimension = embedding_dimension

        # Custom Cypher queries (or defaults)
        self._node_query = node_query or (
            "MATCH (n:CogniNode) RETURN "
            "n.id AS id, "
            "n.entity_type AS type, "
            "n.label AS label, "
            "n.description AS description, "
            "properties(n) AS properties"
        )
        self._edge_query = edge_query or (
            "MATCH (a:CogniNode)-[r]->(b:CogniNode) RETURN "
            "r.id AS id, "
            "a.id AS source, "
            "b.id AS target, "
            "type(r) AS relationship, "
            "properties(r) AS properties"
        )

    @property
    def uri(self) -> str:
        return self._uri

    @property
    def database(self) -> str:
        return self._database

    def _get_driver(self):
        if self._driver is None:
            try:
                from neo4j import GraphDatabase
                self._driver = GraphDatabase.driver(
                    self._uri, auth=(self._username, self._password)
                )
            except ImportError:
                raise ImportError(
                    "Neo4j connector requires 'neo4j'. "
                    "Install with: pip install graqle[neo4j]"
                )
        return self._driver

    # --- Read operations ---

    def load(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """Load graph from Neo4j."""
        driver = self._get_driver()
        nodes: dict[str, Any] = {}
        edges: dict[str, Any] = {}

        with driver.session(database=self._database) as session:
            # Load nodes
            result = session.run(self._node_query)
            for record in result:
                nid = str(record["id"])
                props = dict(record.get("properties", {}))
                # Remove keys already extracted to avoid duplication.
                #
                # CR-012 PR-012c (rulings process note 1): `type` MUST be in
                # this list. The node query aliases `n.entity_type AS type`, so
                # a node that ALSO carries a literal `type` property leaves it
                # in `props`; `Graqle.to_networkx` then calls
                # `G.add_node(nid, ..., type=node.entity_type, **node.properties)`
                # and Python raises "got multiple values for keyword argument
                # 'type'". 0.79.0 tolerated it; the 0.83.0 hydrator collides.
                # The writer already excludes the same keys (see `save`), so
                # this restores symmetry between the read and write paths.
                #
                # CR-DOG-04 PR #389 round-4 (B-1): `chunks` MUST also be in
                # this list. Chunk text is owned exclusively by the dedicated
                # `:Chunk` nodes and loaded via `load_chunks()` /
                # `load_chunks_for_nodes()` -- never via this raw node query.
                # Some pre-existing CogniNode records in the live graph still
                # carry a legacy `chunks` property written directly on the
                # node (predating that model). Leaving it in `props` here
                # meant `graph.lazy_chunks=True` (which skips the eager
                # `load_chunks()` call) still resident-loaded that legacy
                # text, defeating the memory target this flag exists for.
                # `save()` already excludes `chunks` from the write path for
                # the same reason -- the read and write paths must stay
                # symmetric.
                #
                # CR-DOG-04 PR #389 round-10 (ALWAYS-9 fix; Research Lead
                # design note PROGRAMME/design_notes/
                # CR-DOG-04-embedding-strip-byte-identical.md): the round-6
                # strip of the legacy `embedding` property above broke
                # flag-OFF byte-identical serialization on the default
                # (`lazy_chunks=False`) path. `workflow/seed.py`'s
                # `to_runner_graph_dict()` lifts `props["embedding"]` to a
                # top-level key for every `from_neo4j()` graph; unlike
                # `chunks` (re-populated by `load_chunks()`), nothing
                # re-populates a stripped `embedding`, so live
                # CogniNode records silently lost that property for every
                # raw-dict consumer (semantic_auto_connect, fold-back
                # writes). `embedding` is therefore deliberately removed from
                # this exclusion list and left resident; the AC-3
                # memory-footprint reduction that motivated the round-6 strip
                # is deferred to CR-DOG-05, which must gate it behind
                # `lazy_chunks` instead of applying it unconditionally.
                # CR-DOG-05: `embedding` is re-excluded ONLY when the
                # connector was built with strip_embedding=True
                # (graph.lazy_topology); it is then restored per node by
                # Graqle.fetch_embeddings_transient().
                # M-4 (ALWAYS-9): the legacy `chunks` property is likewise
                # stripped ONLY when the connector was built with
                # strip_chunks=True (graph.lazy_chunks); flag-off keeps it,
                # byte-identical to the pre-CR-DOG-04 behaviour.
                for k in ("id", "label", "entity_type", "description", "type"):
                    props.pop(k, None)
                if self._strip_chunks:
                    props.pop("chunks", None)
                if self._strip_embedding:
                    props.pop("embedding", None)
                nodes[nid] = {
                    "label": record.get("label") or nid,
                    "type": record.get("type") or "Entity",
                    "description": record.get("description") or "",
                    "properties": props,
                }

            # Load edges — CR-006a: when r.id is NULL (typed-edge writers that
            # don't set it), build a unique synthetic eid that includes the
            # relationship type and a per-result counter so parallel edges
            # between the same (source, target) pair don't collide in the
            # raw_edges dict and disappear at load time.
            result = session.run(self._edge_query)
            for idx, record in enumerate(result):
                raw_id = record.get("id")
                rel = record.get("relationship") or "RELATED_TO"
                raw_src = record.get("source")
                raw_tgt = record.get("target")
                if raw_src is None or raw_tgt is None:
                    logger.warning(
                        "Skipping malformed edge record at idx=%d "
                        "(missing source or target; raw_id=%s rel=%s)",
                        idx, "yes" if raw_id else "no", rel,
                    )
                    continue
                src = str(raw_src)
                tgt = str(raw_tgt)
                if raw_id:
                    eid = str(raw_id)
                else:
                    eid = f"e_{src}_{tgt}_{rel}_{idx}"
                props = dict(record.get("properties", {}))
                edges[eid] = {
                    "source": src,
                    "target": tgt,
                    "relationship": rel,
                    "weight": props.pop("weight", 1.0),
                    "properties": props,
                }

        logger.info("Loaded %d nodes, %d edges from Neo4j", len(nodes), len(edges))
        return nodes, edges

    def load_chunks(self) -> dict[str, list[dict]]:
        """Load chunks for all nodes. Returns {node_id: [chunk_dicts]}."""
        driver = self._get_driver()
        chunks_by_node: dict[str, list[dict]] = {}

        with driver.session(database=self._database) as session:
            result = session.run(
                "MATCH (n:CogniNode)-[:HAS_CHUNK]->(c:Chunk) "
                "RETURN n.id AS node_id, c.id AS chunk_id, "
                "c.text AS text, c.type AS type, c.index AS idx "
                "ORDER BY n.id, c.index"
            )
            for record in result:
                nid = str(record["node_id"])
                chunk = {
                    "text": record.get("text", ""),
                    "type": record.get("type", "text"),
                }
                chunks_by_node.setdefault(nid, []).append(chunk)

        logger.info(
            "Loaded chunks for %d nodes (%d total chunks)",
            len(chunks_by_node),
            sum(len(c) for c in chunks_by_node.values()),
        )
        return chunks_by_node

    def load_chunks_for_nodes(self, node_ids: list[str]) -> dict[str, list[dict]]:
        """CR-DOG-04: load chunks for a specific subset of nodes only.

        Used by Graqle.ensure_chunks_loaded() for lazy, per-activated-node
        chunk loading when graph.lazy_chunks is enabled, instead of
        load_chunks() pulling every node's chunk text into memory at boot.
        Returns {node_id: [chunk_dicts]} -- same shape as load_chunks().
        An empty node_ids list is a no-op (no driver round-trip).
        """
        if not node_ids:
            return {}

        driver = self._get_driver()
        chunks_by_node: dict[str, list[dict]] = {}

        with driver.session(database=self._database) as session:
            result = session.run(
                "MATCH (n:CogniNode)-[:HAS_CHUNK]->(c:Chunk) "
                "WHERE n.id IN $node_ids "
                "RETURN n.id AS node_id, c.id AS chunk_id, "
                "c.text AS text, c.type AS type, c.index AS idx "
                "ORDER BY n.id, c.index",
                node_ids=list(node_ids),
            )
            for record in result:
                nid = str(record["node_id"])
                chunk = {
                    "text": record.get("text", ""),
                    "type": record.get("type", "text"),
                }
                chunks_by_node.setdefault(nid, []).append(chunk)

        logger.debug(
            "Lazily loaded chunks for %d/%d requested nodes (%d total chunks)",
            len(chunks_by_node), len(node_ids),
            sum(len(c) for c in chunks_by_node.values()),
        )
        return chunks_by_node

    def load_embeddings_for_nodes(self, node_ids: list[str]) -> dict[str, Any]:
        """CR-DOG-05: load the raw `embedding` property for specific nodes only.

        Counterpart of ``strip_embedding=True`` in load(). Returns
        ``{node_id: embedding}`` for nodes that carry the property; nodes
        without it are omitted. An empty node_ids list is a no-op (no driver
        round-trip). Read-only.
        """
        if not node_ids:
            return {}

        driver = self._get_driver()
        embeddings: dict[str, Any] = {}

        with driver.session(database=self._database) as session:
            result = session.run(
                "MATCH (n:CogniNode) WHERE n.id IN $node_ids "
                "AND n.embedding IS NOT NULL "
                "RETURN n.id AS node_id, n.embedding AS embedding",
                node_ids=list(node_ids),
            )
            for record in result:
                embeddings[str(record["node_id"])] = record["embedding"]
        return embeddings

    # --- Write operations ---

    def save(self, nodes: dict[str, Any], edges: dict[str, Any]) -> None:
        """Batch write nodes and edges to Neo4j using UNWIND."""
        driver = self._get_driver()
        skipped_ordered = 0
        stripped_nodes = 0

        # CR-016 PR-016b D6 (10-01 amendment): with the DAG flag ON, the guard looks
        # at the STORED node/edge, not the input dict -- a caller can omit
        # assurance_type / kind from this call even though the node or edge already
        # carries one. M3: this stripping and the ordered-edge skip apply regardless
        # of the flag (an intentional flag-off delta, CR-021 D6: save() is not a
        # restore path for assurance data); only the stored-state lookup is flag-gated.
        dag_on = os.environ.get(ENV_FLAG, "").strip().lower() in _FLAG_TRUTHY
        stored_assurance_ids: set[str] = set()
        stored_ordered_edge_ids: set[str] = set()
        if dag_on and (nodes or edges):
            with driver.session(database=self._database) as lookup:
                if nodes:
                    stored_assurance_ids = {
                        r["id"]
                        for r in lookup.run(
                            "UNWIND $ids AS id MATCH (n:CogniNode {id: id}) "
                            "WHERE n.assurance_type IS NOT NULL RETURN n.id AS id",
                            ids=list(nodes),
                        )
                    }
                if edges:
                    stored_ordered_edge_ids = {
                        r["id"]
                        for r in lookup.run(
                            "UNWIND $ids AS id MATCH ()-[r:RELATES_TO {id: id}]->() "
                            "WHERE r.kind IN $kinds RETURN r.id AS id",
                            ids=list(edges),
                            kinds=list(_ORDERED_EDGE_KINDS),
                        )
                    }

        # Prepare node data
        node_rows = []
        for nid, data in nodes.items():
            row: dict[str, Any] = {
                "id": nid,
                "label": data.get("label", nid),
                "entity_type": data.get("type", data.get("entity_type", "Entity")),
                "description": data.get("description", ""),
            }
            # Flatten simple properties (strings/numbers only)
            props = data.get("properties", {})
            # CR-016 PR-016b: save() is not an assurance write path. It never
            # writes the write-once fields of an assurance node, nor the
            # properties only the write path sets; existing values are kept
            # because ``SET n += row`` does not remove absent keys.
            skip: frozenset[str] | set[str] = _ASSURANCE_RESERVED
            if "assurance_type" in props or nid in stored_assurance_ids:
                skip = _ASSURANCE_RESERVED | set(_ASSURANCE_WRITE_ONCE)
                stripped_nodes += 1
            for k, v in props.items():
                if k not in ("id", "label", "entity_type", "description", "chunks"):
                    if k in skip:
                        continue
                    if isinstance(v, (str, int, float, bool)):
                        row[k] = v
                    elif (
                        isinstance(v, (list, tuple))
                        and v
                        and all(isinstance(i, str) for i in v)
                    ):
                        # CR-LEARN-01: homogeneous string lists (lesson tags)
                        # are a native Neo4j property type; they used to be
                        # dropped silently on persist.
                        row[k] = list(v)
            node_rows.append(row)

        # Prepare edge data
        edge_rows = []
        for eid, data in edges.items():
            row = {
                "id": eid,
                "source": str(data["source"]),
                "target": str(data["target"]),
                "relationship": data.get("relationship", "RELATED_TO"),
                "weight": data.get("weight", 1.0),
            }
            # CR-016 PR-016b: closed allowlist pass-through, only for edges that
            # carry an assurance ``kind``.
            eprops = data.get("properties") or {}
            kind = data.get("kind", eprops.get("kind"))
            is_ordered = (kind is not None and str(kind) in _ORDERED_EDGE_KINDS) or (
                eid in stored_ordered_edge_ids
            )
            if is_ordered:
                skipped_ordered += 1
                continue
            if kind is not None:
                merged = {**eprops, **{k: data[k] for k in _ASSURANCE_EDGE_PROPS if k in data}}
                row["props"] = {
                    k: merged[k]
                    for k in _ASSURANCE_EDGE_PROPS
                    if k in merged and isinstance(merged[k], (str, int, float, bool))
                }
            edge_rows.append(row)
        if skipped_ordered:
            logger.warning(
                "save() skipped %d SUPERSEDES/CORRECTS edge(s): they are written only "
                "through Neo4jBatchPersister.persist_assurance_ops",
                skipped_ordered,
            )
        if stripped_nodes:
            # M3: WARNING, not DEBUG -- this is a flag-off save() into a fresh DB
            # (restore, backend move) silently dropping assurance write-once fields,
            # not a routine no-op.
            logger.warning(
                "save() left write-once fields untouched on %d assurance node(s)", stripped_nodes
            )

        with driver.session(database=self._database) as session:
            # Batch UNWIND nodes
            if node_rows:
                session.run(
                    "UNWIND $rows AS row "
                    "MERGE (n:CogniNode {id: row.id}) "
                    "SET n += row",
                    rows=node_rows,
                )

            # Batch UNWIND edges — CR-006b: group by sanitised relationship
            # type and run one UNWIND per type so parallel typed edges (CALLS,
            # DEFINES, IMPORTS, USES_ENVVAR, ...) are stored as distinct native
            # Neo4j relationships instead of all collapsing to :RELATED_TO.
            # Rel type is interpolated into the Cypher string after passing
            # through _sanitise_rel_type so injection is impossible — any
            # non-identifier shape falls back to :RELATED_TO.
            rel_type_count = 0
            if edge_rows:
                by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
                with_kind: dict[str, list[dict[str, Any]]] = defaultdict(list)
                for row in edge_rows:
                    rtype = _sanitise_rel_type(row.get("relationship"))
                    (with_kind if "props" in row else by_type)[rtype].append(row)
                rel_type_count = len(set(by_type) | set(with_kind))
                for rtype, rows in by_type.items():
                    session.run(
                        f"UNWIND $rows AS row "
                        f"MATCH (a:CogniNode {{id: row.source}}) "
                        f"MATCH (b:CogniNode {{id: row.target}}) "
                        f"MERGE (a)-[r:{rtype} {{id: row.id}}]->(b) "
                        f"SET r.relationship = row.relationship, "
                        f"    r.weight = row.weight",
                        rows=rows,
                    )
                # CR-016 PR-016b: edges carrying an assurance kind get the
                # allowlisted properties too. A separate statement, so edges
                # without a kind keep their exact Cypher (AC-1 golden).
                for rtype, rows in with_kind.items():
                    session.run(
                        f"UNWIND $rows AS row "
                        f"MATCH (a:CogniNode {{id: row.source}}) "
                        f"MATCH (b:CogniNode {{id: row.target}}) "
                        f"MERGE (a)-[r:{rtype} {{id: row.id}}]->(b) "
                        f"SET r.relationship = row.relationship, "
                        f"    r.weight = row.weight, "
                        f"    r += row.props",
                        rows=rows,
                    )

        logger.info(
            "Saved %d nodes, %d edges to Neo4j (across %d rel types)",
            len(node_rows), len(edge_rows), rel_type_count,
        )

    def _fetch_existing_chunk_hashes(self, chunk_ids: list[str]) -> dict[str, str]:
        """Batch-fetch stored content_hash for existing :Chunk nodes (CR-GROW-02).

        A chunk_id missing from the result (new chunk, or an existing chunk
        written before this change with no content_hash property yet) is
        simply absent from the returned dict, so it falls into "needs
        (re-)embedding" by construction. Never raises: a read failure here
        only means more chunks get re-embedded than strictly necessary, not
        that any get skipped incorrectly -- the skip optimisation degrades,
        it never corrupts data.
        """
        if not chunk_ids:
            return {}
        try:
            driver = self._get_driver()
            hashes: dict[str, str] = {}
            with driver.session(database=self._database) as session:
                result = session.run(
                    "MATCH (c:Chunk) WHERE c.id IN $ids "
                    "RETURN c.id AS id, c.content_hash AS hash",
                    ids=chunk_ids,
                )
                for record in result:
                    h = record.get("hash")
                    if h:
                        hashes[str(record["id"])] = str(h)
            return hashes
        except Exception as exc:  # noqa: BLE001
            logger.info(
                "Could not fetch existing chunk hashes (%s) -- treating all as changed",
                exc,
            )
            return {}

    def save_chunks(
        self,
        chunks_by_node: dict[str, list[dict]],
        embed_fn: Any | None = None,
        max_workers: int = 8,
        max_retries: int = 3,
        stats_out: dict[str, int] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> int:
        """Create :Chunk nodes with :HAS_CHUNK relationships and optional embeddings.

        Args:
            chunks_by_node: {node_id: [{text, type, ...}, ...]}
            embed_fn: Optional callable(text) -> list[float] for generating embeddings.
            max_workers: CR-GROW-02 -- bounded concurrency for embed_fn calls when
                embed_fn is set (default 8 in flight). Ignored when embed_fn is None.
            max_retries: CR-GROW-02 -- retries (with exponential backoff) for a
                transient (throttling/ModelError-shaped) embed_fn failure before
                that chunk is counted as failed. Ignored when embed_fn is None.
            stats_out: CR-GROW-02 -- optional dict the caller provides to receive
                {"unchanged", "reembedded", "failed"} chunk counts for this call
                (unchanged = content hash matched the stored Chunk and was not
                re-embedded; failed = exhausted retries or hit a non-transient
                error). Untouched when embed_fn is None, since no hash
                comparison happens on that path.

        Returns:
            Total number of valid (non-empty-text) chunks in chunks_by_node --
            unchanged from the pre-CR-GROW-02 contract (every pre-existing
            caller of this method reads this as "how many chunks
            chunks_by_node described", not "how many Cypher rows were written
            this call").
        """
        driver = self._get_driver()
        total = 0

        chunk_rows: list[dict[str, Any]] = []
        for nid, chunks in chunks_by_node.items():
            for idx, chunk in enumerate(chunks):
                text = chunk.get("text", "") if isinstance(chunk, dict) else str(chunk)
                if not text:
                    continue
                row: dict[str, Any] = {
                    "chunk_id": f"{nid}_chunk_{idx}",
                    "node_id": nid,
                    "text": text,
                    "type": chunk.get("type", "text") if isinstance(chunk, dict) else "text",
                    "index": idx,
                }
                chunk_rows.append(row)
                total += 1

        if not chunk_rows:
            return 0

        if embed_fn is None:
            # Unchanged pre-CR-GROW-02 path: no hash comparison, no
            # concurrency -- every row is written as-is (no embedding).
            with driver.session(database=self._database) as session:
                batch_size = 500
                for i in range(0, len(chunk_rows), batch_size):
                    batch = chunk_rows[i : i + batch_size]
                    session.run(
                        "UNWIND $rows AS row "
                        "MATCH (n:CogniNode {id: row.node_id}) "
                        "MERGE (c:Chunk {id: row.chunk_id}) "
                        "SET c.text = row.text, c.type = row.type, "
                        "    c.index = row.index "
                        "MERGE (n)-[:HAS_CHUNK]->(c)",
                        rows=batch,
                    )
            logger.info("Saved %d chunks for %d nodes to Neo4j", total, len(chunks_by_node))
            return total

        # ── CR-GROW-02: embed_fn path -- content-hash skip + bounded concurrency ──
        for row in chunk_rows:
            row["content_hash"] = _chunk_content_hash(row["text"])

        existing_hashes = self._fetch_existing_chunk_hashes(
            [row["chunk_id"] for row in chunk_rows]
        )

        to_embed = [
            row for row in chunk_rows
            if existing_hashes.get(row["chunk_id"]) != row["content_hash"]
        ]
        unchanged_count = len(chunk_rows) - len(to_embed)

        embedded_rows: list[dict[str, Any]] = []
        failed_count = 0
        if to_embed:
            workers = max(1, min(max_workers, len(to_embed)))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                future_to_row = {
                    pool.submit(
                        _embed_with_retry, embed_fn, row["text"], max_retries, 0.5,
                        sleep_fn or time.sleep,
                    ): row
                    for row in to_embed
                }
                for future in as_completed(future_to_row):
                    row = future_to_row[future]
                    try:
                        row["embedding"] = future.result()
                        embedded_rows.append(row)
                    except Exception as exc:  # noqa: BLE001
                        failed_count += 1
                        logger.warning(
                            "Embedding failed for %s chunk %s after retries: %s",
                            row["node_id"], row["chunk_id"], exc,
                        )

        if stats_out is not None:
            stats_out["unchanged"] = unchanged_count
            stats_out["reembedded"] = len(embedded_rows)
            stats_out["failed"] = failed_count

        if embedded_rows:
            with driver.session(database=self._database) as session:
                batch_size = 500
                for i in range(0, len(embedded_rows), batch_size):
                    batch = embedded_rows[i : i + batch_size]
                    session.run(
                        "UNWIND $rows AS row "
                        "MATCH (n:CogniNode {id: row.node_id}) "
                        "MERGE (c:Chunk {id: row.chunk_id}) "
                        "SET c.text = row.text, c.type = row.type, "
                        "    c.index = row.index, c.embedding = row.embedding, "
                        "    c.content_hash = row.content_hash "
                        "MERGE (n)-[:HAS_CHUNK]->(c)",
                        rows=batch,
                    )

        logger.info(
            "Saved %d chunks for %d nodes to Neo4j (%d unchanged skipped, "
            "%d re-embedded, %d failed)",
            len(embedded_rows), len(chunks_by_node), unchanged_count,
            len(embedded_rows), failed_count,
        )
        return total

    # --- Schema management ---

    def create_schema(self) -> None:
        """Create constraints and vector index for GraQle schema."""
        driver = self._get_driver()

        with driver.session(database=self._database) as session:
            # Uniqueness constraints
            session.run(
                "CREATE CONSTRAINT cogninode_id IF NOT EXISTS "
                "FOR (n:CogniNode) REQUIRE n.id IS UNIQUE"
            )
            session.run(
                "CREATE CONSTRAINT chunk_id IF NOT EXISTS "
                "FOR (c:Chunk) REQUIRE c.id IS UNIQUE"
            )

            # Vector index on chunk embeddings
            session.run(
                "CREATE VECTOR INDEX $index_name IF NOT EXISTS "
                "FOR (c:Chunk) ON (c.embedding) "
                "OPTIONS {indexConfig: {"
                "  `vector.dimensions`: $dimensions, "
                "  `vector.similarity_function`: 'cosine'"
                "}}",
                index_name=self._vector_index_name,
                dimensions=self._embedding_dimension,
            )

        logger.info(
            "Schema created: CogniNode/Chunk constraints + vector index '%s' (%d-dim)",
            self._vector_index_name,
            self._embedding_dimension,
        )

        # CR-016 PR-016b: the assurance schema exists only with the DAG flag on,
        # so flag off issues exactly the statements above (AC-1).
        if os.environ.get(ENV_FLAG, "").strip().lower() in _FLAG_TRUTHY:
            self.create_assurance_schema()

    # CR-LEARN-01 item 4: statements the learn write path relies on. The id
    # uniqueness constraint backs the ``MERGE (n:CogniNode {id: ...})`` in
    # ``save()``; the entity_type index backs lessons/preflight lookups.
    LEARN_INDEX_STATEMENTS: tuple[str, ...] = (
        "CREATE CONSTRAINT cogninode_id IF NOT EXISTS "
        "FOR (n:CogniNode) REQUIRE n.id IS UNIQUE",
        "CREATE INDEX cogninode_entity_type IF NOT EXISTS "
        "FOR (n:CogniNode) ON (n.entity_type)",
    )

    def create_learn_indexes(self) -> None:
        """Explicitly create the learn-path constraint and index (idempotent).

        Schema DDL never runs on the learn path; it runs only from this method,
        reached through ``graq neo4j-learn-indexes``. Raises on failure.
        """
        driver = self._get_driver()
        with driver.session(database=self._database) as session:
            for stmt in self.LEARN_INDEX_STATEMENTS:
                session.run(stmt)
        self._learn_indexes_ready = True

    def ensure_learn_indexes(self) -> bool:
        """Check (read-only) that the learn-path indexes exist; never create.

        Issues only ``SHOW CONSTRAINTS`` / ``SHOW INDEXES``. Returns True when
        both the CogniNode ``id`` uniqueness constraint and a CogniNode
        ``entity_type`` index exist (cached once true), False when one is
        missing or the check could not run. A missing index logs one warning
        naming the explicit command; it never raises and never blocks a learn.
        """
        if getattr(self, "_learn_indexes_ready", False):
            return True
        try:
            driver = self._get_driver()
            with driver.session(database=self._database) as session:
                constraints = list(session.run(
                    "SHOW CONSTRAINTS YIELD labelsOrTypes, properties, type"
                ))
                indexes = list(session.run(
                    "SHOW INDEXES YIELD labelsOrTypes, properties"
                ))
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "ensure_learn_indexes check failed (%s); learn writes continue",
                type(exc).__name__,
            )
            return False

        def _on(rec: Any, prop: str) -> bool:
            return list(rec["labelsOrTypes"] or []) == ["CogniNode"] and list(
                rec["properties"] or []
            ) == [prop]

        has_id = any(
            _on(r, "id") and "UNIQUE" in str(r["type"]).upper() for r in constraints
        )
        has_type = any(_on(r, "entity_type") for r in indexes)
        if has_id and has_type:
            self._learn_indexes_ready = True
            return True
        if not getattr(self, "_learn_indexes_warned", False):
            self._learn_indexes_warned = True
            missing = [n for n, ok in (("id constraint", has_id), ("entity_type index", has_type)) if not ok]
            logger.warning(
                "CogniNode %s missing; learn writes are unindexed. "
                "Run 'graq neo4j-learn-indexes' to create them.",
                " and ".join(missing),
            )
        return False

    # --- DAG-2026 CR-016 PR-016b: assurance schema, labels and reads ---

    def create_assurance_schema(self) -> None:
        """Create the assurance indexes and the DB constraints (idempotent).

        Constraints (measured on Neo4j Community Edition 2026.02.2): composite
        node uniqueness on ``(canonical_id, scope_key, valid_from)`` and
        relationship-property uniqueness on the four SUPERSEDES/CORRECTS
        cardinality properties. Nodes and edges missing the properties are not
        constrained, so substrate data is unaffected. Every statement uses
        ``IF NOT EXISTS``.
        """
        from graqle.ontology.assurance_integrity import ASSURANCE_CONSTRAINTS  # lazy

        driver = self._get_driver()
        with driver.session(database=self._database) as session:
            for stmt in (
                "CREATE INDEX cogninode_assurance_type IF NOT EXISTS "
                "FOR (n:CogniNode) ON (n.assurance_type)",
                "CREATE INDEX cogninode_scope_key IF NOT EXISTS FOR (n:CogniNode) ON (n.scope_key)",
                "CREATE INDEX cogninode_lifecycle IF NOT EXISTS "
                "FOR (n:CogniNode) ON (n.lifecycle_status)",
                "CREATE INDEX relates_to_kind IF NOT EXISTS FOR ()-[r:RELATES_TO]-() ON (r.kind)",
                *ASSURANCE_CONSTRAINTS.values(),
            ):
                session.run(stmt)
        logger.info(
            "Assurance schema ensured: 4 indexes + %d constraints", len(ASSURANCE_CONSTRAINTS)
        )

    def apply_secondary_labels(self) -> int:
        """Add the optional class label (``:Claim`` ...) to assurance nodes.

        Labels cannot be parameters, so there is one static statement per
        :class:`AssuranceClass` member, generated from the enum, never from
        input (CR-016 §3.2). The ``assurance_type`` property stays authoritative.
        """
        from graqle.ontology.assurance import AssuranceClass  # lazy

        total = 0
        driver = self._get_driver()
        with driver.session(database=self._database) as session:
            for cls in AssuranceClass:
                rec = session.run(
                    f"MATCH (n:CogniNode {{assurance_type: '{cls.value}'}}) "
                    f"WHERE NOT n:{cls.value} SET n:{cls.value} RETURN count(n) AS c"
                ).single()
                total += int(rec["c"]) if rec else 0
        return total

    def remove_secondary_labels(self) -> int:
        """Remove every assurance class label (static statements, as above)."""
        from graqle.ontology.assurance import AssuranceClass  # lazy

        total = 0
        driver = self._get_driver()
        with driver.session(database=self._database) as session:
            for cls in AssuranceClass:
                rec = session.run(
                    f"MATCH (n:CogniNode:{cls.value}) REMOVE n:{cls.value} RETURN count(n) AS c"
                ).single()
                total += int(rec["c"]) if rec else 0
        return total

    def read_assurance_rows(
        self, queries: list[tuple[str, dict[str, Any]]]
    ) -> list[list[dict[str, Any]]]:
        """Run read-only queries in ONE read transaction; one row list per query."""
        driver = self._get_driver()

        def _read(tx: Any) -> list[list[dict[str, Any]]]:
            return [[dict(r) for r in tx.run(q, **params)] for q, params in queries]

        with driver.session(database=self._database) as session:
            return session.execute_read(_read)

    # --- Layer 5 tamper-evidence: :CommittedBatch schema (R25-EU01 Task 1.6) ---

    def create_committed_batch_schema(self) -> None:
        """Create the ``:CommittedBatch`` constraint + indexes (idempotent).

        This is the Neo4j side of R25-EU01 Task 1.6 / ADR-RT-003 §8.1. It is
        deliberately a SEPARATE method from :meth:`create_schema` so a deployment
        can adopt Layer 5 on its own timeline (the layer-switch architecture):
        the core CogniNode/Chunk schema is unchanged, and this migration only
        runs when Layer 5 is enabled.

        Schema (single-label, NOT multi-label — §8.1: multi-label is
        Community-Edition-incompatible at 10M nodes; a single label plus a
        ``batch_quarter`` property partition is the supported shape):

        * ``CONSTRAINT batch_id_unique`` — ``:CommittedBatch.batch_id`` UNIQUE.
          This is what makes the per-batch persist idempotent (a MERGE on
          ``batch_id`` can never create a duplicate batch node).
        * ``INDEX batch_committed_at`` on ``committed_at_iso`` — time-range scans.
        * ``INDEX batch_rekor_index`` on ``rekor_log_index`` — anchor lookups.
        * ``INDEX batch_quarter_idx`` on ``batch_quarter`` — the C-P2-2
          time-bucketed partition key (e.g. ``"2026-Q2"``), so index growth at
          10M+ committed batches stays bounded per quarter rather than scanning
          the whole label.

        Every statement uses ``IF NOT EXISTS`` so re-running is a safe no-op —
        the method can be called on every Layer-5 startup without migration
        bookkeeping.
        """
        driver = self._get_driver()

        with driver.session(database=self._database) as session:
            session.run(
                "CREATE CONSTRAINT batch_id_unique IF NOT EXISTS "
                "FOR (b:CommittedBatch) REQUIRE b.batch_id IS UNIQUE"
            )
            session.run(
                "CREATE INDEX batch_committed_at IF NOT EXISTS "
                "FOR (b:CommittedBatch) ON (b.committed_at_iso)"
            )
            session.run(
                "CREATE INDEX batch_rekor_index IF NOT EXISTS "
                "FOR (b:CommittedBatch) ON (b.rekor_log_index)"
            )
            session.run(
                "CREATE INDEX batch_quarter_idx IF NOT EXISTS "
                "FOR (b:CommittedBatch) ON (b.batch_quarter)"
            )

        logger.info(
            "Layer 5 schema created: :CommittedBatch batch_id constraint + "
            "committed_at/rekor_index/batch_quarter indexes"
        )

    def persist_committed_batch(
        self,
        batch_props: dict[str, Any],
        record_hashes: list[str] | None = None,
    ) -> None:
        """MERGE one ``:CommittedBatch`` node and link its records (one transaction).

        Idempotency contract (write-once): the batch node is MERGEd on its
        ``batch_id`` and its immutable commitment properties are set ON CREATE
        only — a re-persist of the same ``batch_id`` (e.g. a deferred-mirror
        reconciliation re-run) never rewrites the root, anchor, or timestamps.
        The whole node + all ``[:COMMITTED_IN]`` edges are written in a single
        ``session.execute_write`` transaction so a partial batch can never be
        observed: either the batch node and all its record links land together,
        or nothing does and the exception propagates to the committer (which then
        rolls its commit records back per its contract).

        Parameters
        ----------
        batch_props:
            The ``:CommittedBatch`` property map. ``batch_id`` is REQUIRED and is
            the MERGE key; all other keys are set ON CREATE. ``batch_quarter`` is
            derived here from ``committed_at_iso`` if absent (so callers need not
            compute it).
        record_hashes:
            Content-addresses of the governed records committed in this batch.
            Each is linked ``(:CogniNode {record_hash})-[:COMMITTED_IN]->(batch)``
            via MERGE (so re-linking is idempotent too). Records whose node does
            not (yet) exist in the KG are silently skipped by the OPTIONAL MATCH —
            the batch node itself is still the durable system-of-record mirror of
            the authoritative Rekor anchor.

        Raises
        ------
        KeyError
            If ``batch_props`` lacks ``batch_id`` (programmer error — surfaced,
            never silently persisted as an anonymous batch).
        Exception
            Any driver/transaction error propagates unchanged so the committer's
            ``kg_persist`` rollback path engages.
        """
        batch_id = batch_props["batch_id"]  # KeyError if missing — intentional.
        if not isinstance(batch_id, str) or not batch_id:
            # Never MERGE an anonymous/empty-id batch node: the batch_id is the
            # uniqueness key + the join target for [:COMMITTED_IN], so an empty
            # id would silently collapse distinct batches together.
            raise ValueError("batch_props['batch_id'] must be a non-empty string")
        props = dict(batch_props)
        if props.get("batch_quarter") is None:
            props["batch_quarter"] = _batch_quarter_of(props.get("committed_at_iso"))
        hashes = list(record_hashes or [])

        driver = self._get_driver()

        def _write(tx: Any) -> None:
            # ON CREATE SET makes the commitment fields write-once: an existing
            # batch (same batch_id) keeps its original anchored properties.
            tx.run(
                "MERGE (b:CommittedBatch {batch_id: $batch_id}) "
                "ON CREATE SET b += $props",
                batch_id=batch_id,
                props=props,
            )
            if hashes:
                # OPTIONAL MATCH so an absent record node skips its edge rather
                # than aborting the whole batch persist. MERGE on the edge keeps
                # re-linking idempotent.
                tx.run(
                    "MATCH (b:CommittedBatch {batch_id: $batch_id}) "
                    "UNWIND $hashes AS rh "
                    "OPTIONAL MATCH (n:CogniNode {record_hash: rh}) "
                    "WITH b, n WHERE n IS NOT NULL "
                    "MERGE (n)-[:COMMITTED_IN]->(b)",
                    batch_id=batch_id,
                    hashes=hashes,
                )

        with driver.session(database=self._database) as session:
            session.execute_write(_write)

        logger.info(
            "Persisted :CommittedBatch %s (quarter=%s, %d record link(s))",
            batch_id, props["batch_quarter"], len(hashes),
        )

    # --- CR-017 PR-017b: assurance mutations, read sessions, recompute queue ---

    @contextmanager
    def read_session(self) -> Iterator[Any]:
        """A read-only session for planning passes (propagation never writes)."""
        driver = self._get_driver()
        with driver.session(database=self._database, default_access_mode="READ") as session:
            yield session

    @staticmethod
    def _assurance_props(raw: dict[str, Any]) -> dict[str, Any]:
        """Flatten a model dump to Neo4j property types: drop None, JSON-encode nested maps."""
        import json

        out: dict[str, Any] = {}
        for key, value in raw.items():
            if value is None:
                continue
            out[key] = json.dumps(value, sort_keys=True) if isinstance(value, dict) else value
        return out

    def create_recompute_schema(self) -> None:
        """Idempotently create the ``:RecomputeTask`` uniqueness constraint (additive)."""
        driver = self._get_driver()
        with driver.session(database=self._database) as session:
            session.run(
                "CREATE CONSTRAINT recompute_task_id IF NOT EXISTS "
                "FOR (t:RecomputeTask) REQUIRE t.task_id IS UNIQUE"
            )

    def backfill_assurance_seq(self, batch_size: int) -> int:
        """Give every CogniNode without one ``assurance_seq = 0``; returns the nodes written.

        Optional: readers treat an absent sequence as 0, so the mutation path does not need
        this. It is never called implicitly. Runs in batches of ``batch_size``.
        """
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
            raise ValueError("batch_size must be a positive integer")
        driver = self._get_driver()
        total = 0
        with driver.session(database=self._database) as session:
            while True:
                rec = session.run(
                    "MATCH (n:CogniNode) WHERE n.assurance_seq IS NULL "
                    "WITH n LIMIT $batch SET n.assurance_seq = 0 RETURN count(n) AS c",
                    batch=batch_size,
                ).single()
                written = int(rec["c"]) if rec else 0
                if written == 0:
                    return total
                total += written

    def persist_assurance_mutation(self, m: Any) -> dict[str, Any]:
        """Commit one ``AssuranceMutation`` in a single write transaction (CR-017 section 5.5).

        ``m`` is duck-typed (this module never imports the assurance layer). Properties:

        * The event is written once. If it already exists the call is an idempotent replay
          and writes nothing else.
        * Every planned node is locked, then its ``assurance_seq`` is compared with the
          planned value. Any difference raises ``WriteCollisionError`` inside the
          transaction, so the event, nodes, edges and tasks are all rolled back.
        * Edges and tasks must find their endpoints; a missing endpoint raises and rolls back.
        """
        from graqle.governance.tamper_evidence.kg_persist import (  # lazy
            KgPersistError,
            WriteCollisionError,
        )

        node_rows = [{"node_id": w.node_id, "expected_seq": w.expected_seq, "set_props": dict(w.set_props)} for w in m.node_writes]
        ids = [r["node_id"] for r in node_rows]
        if len(set(ids)) != len(ids):
            raise KgPersistError("a mutation may write each node at most once")
        node_rows.sort(key=lambda r: r["node_id"])  # stable lock order across concurrent writers
        edge_rows = [e.model_dump() for e in m.edge_writes]
        task_rows = [{"task_id": t.task_id, "node_id": t.node_id, "props": t.model_dump()} for t in m.tasks]
        event_id = m.event.event_id
        event_props = self._assurance_props(m.event.model_dump(mode="json"))

        def _write(tx: Any) -> dict[str, Any]:
            rec = tx.run(
                "MERGE (e:CogniNode {id: $id}) ON CREATE SET e += $props, e.created_in_tx = true "
                "WITH e, (e.created_in_tx IS NOT NULL) AS fresh REMOVE e.created_in_tx RETURN fresh",
                id=event_id,
                props=event_props,
            ).single()
            if rec is None:
                raise KgPersistError(f"event {event_id} could not be written")
            if not rec["fresh"]:
                return {"mutation_id": m.mutation_id, "replayed": True}
            written = 0
            if node_rows:
                # Take the write locks first so the sequence comparison below reads committed state.
                tx.run(
                    "UNWIND $ids AS nid MATCH (n:CogniNode {id: nid}) SET n.assurance_seq = coalesce(n.assurance_seq, 0)",
                    ids=[r["node_id"] for r in node_rows],
                ).consume()
                # Compare BEFORE writing so the error names the first genuinely stale node.
                found = {
                    r["id"]: r["act"]
                    for r in tx.run(
                        "UNWIND $ids AS nid MATCH (n:CogniNode {id: nid}) "
                        "RETURN n.id AS id, coalesce(n.assurance_seq, 0) AS act",
                        ids=[r["node_id"] for r in node_rows],
                    )
                }
                for row in node_rows:
                    if row["node_id"] not in found:
                        raise KgPersistError(f"planned node {row['node_id']!r} does not exist")
                    if found[row["node_id"]] != row["expected_seq"]:
                        raise WriteCollisionError(row["node_id"], row["expected_seq"], found[row["node_id"]])
                res = tx.run(
                    "UNWIND $rows AS row MATCH (n:CogniNode {id: row.node_id}) "
                    "WHERE coalesce(n.assurance_seq, 0) = row.expected_seq "
                    "SET n += row.set_props, n.assurance_seq = coalesce(n.assurance_seq, 0) + 1 "
                    "RETURN count(n) AS written",
                    rows=node_rows,
                ).single()
                written = int(res["written"]) if res else 0
                if written != len(node_rows):  # the locks make this unreachable unless the DB misbehaves
                    raise KgPersistError("node write count mismatch; mutation aborted")
            edges = 0
            if edge_rows:
                res = tx.run(
                    "UNWIND $rows AS row MATCH (a:CogniNode {id: row.source_id}), (b:CogniNode {id: row.target_id}) "
                    "MERGE (a)-[r:RELATES_TO {id: row.edge_id}]->(b) SET r.kind = row.kind, r += row.props "
                    "RETURN count(r) AS n",
                    rows=edge_rows,
                ).single()
                edges = int(res["n"]) if res else 0
                if edges != len(edge_rows):
                    raise KgPersistError("an edge endpoint does not exist; mutation aborted")
            tasks = 0
            if task_rows:
                res = tx.run(
                    "UNWIND $rows AS row MATCH (n:CogniNode {id: row.node_id}) "
                    "MERGE (t:RecomputeTask {task_id: row.task_id}) ON CREATE SET t += row.props "
                    "MERGE (t)-[u:RELATES_TO {id: 'e_' + row.task_id}]->(n) SET u.kind = 'USED' "
                    "RETURN count(t) AS n",
                    rows=task_rows,
                ).single()
                tasks = int(res["n"]) if res else 0
                if tasks != len(task_rows):
                    raise KgPersistError("a recompute task target does not exist; mutation aborted")
            return {
                "mutation_id": m.mutation_id,
                "replayed": False,
                "nodes_written": written,
                "edges_written": edges,
                "tasks_written": tasks,
            }

        driver = self._get_driver()
        with driver.session(database=self._database) as session:
            return session.execute_write(_write)

    def claim_recompute_tasks(self, batch_size: int) -> list[dict[str, Any]]:
        """Move up to ``batch_size`` QUEUED tasks to RUNNING in one transaction; returns them.

        The claim writes a token first (taking the node lock) and re-checks the state
        afterwards, so two workers never receive the same task.
        """
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
            raise ValueError("batch_size must be a positive integer")

        def _claim(tx: Any) -> list[dict[str, Any]]:
            rows = tx.run(
                "MATCH (t:RecomputeTask) WHERE t.state = 'QUEUED' "
                "WITH t ORDER BY t.enqueued_at, t.task_id LIMIT $n "
                "SET t.claim_token = $token "
                "WITH t WHERE t.state = 'QUEUED' "
                "SET t.state = 'RUNNING' "
                "RETURN properties(t) AS props",
                n=batch_size,
                token=hashlib.sha256(os.urandom(16)).hexdigest()[:16],
            )
            return [dict(r["props"]) for r in rows]

        driver = self._get_driver()
        with driver.session(database=self._database) as session:
            return session.execute_write(_claim)

    def set_recompute_task_state(self, task_id: str, state: str, attempts: int, error: str | None = None) -> None:
        """Set a task's state and attempt count; raises if the task does not exist."""
        driver = self._get_driver()
        with driver.session(database=self._database) as session:
            rec = session.run(
                "MATCH (t:RecomputeTask {task_id: $id}) "
                "SET t.state = $state, t.attempts = $attempts, t.last_error = $error "
                "RETURN count(t) AS n",
                id=task_id,
                state=state,
                attempts=attempts,
                error=error,
            ).single()
        if rec is None or int(rec["n"]) != 1:
            raise ValueError(f"recompute task {task_id!r} not found")

    def count_uncommitted_records(self) -> int:
        """Count governed-trace records not yet linked to any ``:CommittedBatch``.

        This is the size of the v058_legacy backfill set — governed records that
        predate Layer 5 and have no ``[:COMMITTED_IN]`` edge yet. The committer's
        one-time bootstrap (first batcher run) retroactively commits them; this
        helper lets the bootstrap report how many remain (and lets a health check
        confirm the backfill drained to zero).

        Only nodes flagged ``governed_trace = true`` are counted — ordinary
        CogniNodes are code/architecture nodes, not audit records, and are never
        committed.
        """
        driver = self._get_driver()
        with driver.session(database=self._database) as session:
            result = session.run(
                "MATCH (n:CogniNode {governed_trace: true}) "
                "WHERE NOT (n)-[:COMMITTED_IN]->(:CommittedBatch) "
                "RETURN count(n) AS cnt"
            )
            record = result.single()
            return int(record["cnt"]) if record else 0

    # --- Layer 5 tamper-evidence: monotonic-on CAS persistence (PR-6.5) ---

    def persist_monotonic_on(
        self,
        layer_id: str,
        first_record_at_iso: str,
        first_record_id: str | None = None,
    ) -> bool:
        """Atomically persist a layer's monotonic-on flip (LS-7 / ADR-RT-003 §8.2).

        This is the cross-process companion to the in-process flip in
        :meth:`graqle.governance.layer_status.LayerStatusRegistry`. PR-6 made the
        flip race-free *within* one process (an RLock); this makes it race-free
        *across* processes by persisting the flag with a single write-once
        compare-and-set in Neo4j.

        Write-once is enforced with **COALESCE**, not ``ON CREATE`` /
        ``ON MATCH`` (ADR-RT-003 §8.2 decision #7). ``ON CREATE`` only fires when
        the MERGE creates the node, so two writers that both MERGE an already
        existing ``:LayerStatus`` node — created, say, by an earlier *enable*
        transition before the first record — would both take the ``ON MATCH``
        branch and could each rewrite ``first_record_at_iso``: a double flip with
        conflicting first-record provenance. ``COALESCE(s.monotonic_on, true)``
        instead keeps the first non-null value regardless of which writer arrives
        first or whether the node pre-existed, so the flip is genuinely write-once
        and the first-record fields are pinned to the winner's values for all
        time (LS-6: never cleared, never rewritten).

        The whole thing runs in one ``execute_write`` transaction and reads back
        whether THIS writer was the one that performed the transition. ``was_off``
        captures the pre-state inside the transaction (so it reflects the value
        the CAS actually saw, not a racy pre-read); the caller can use the return
        to record an audit transition exactly once.

        Parameters
        ----------
        layer_id:
            Canonical governance layer id (the MERGE key — one ``:LayerStatus``
            node per layer).
        first_record_at_iso:
            UTC ISO-8601 timestamp of the first governed record under this layer.
            Pinned write-once via COALESCE; ignored if already set.
        first_record_id:
            Optional id of the originating governed record, pinned write-once for
            provenance. ``None`` leaves the persisted field unset.

        Returns
        -------
        bool
            ``True`` if this call performed the flip (the layer was not yet
            monotonic-on and is now), ``False`` if it was already monotonic-on
            (idempotent no-op on the persisted state). Exactly one concurrent
            writer per layer can ever get ``True`` — that is the LS-7 guarantee.

        Raises
        ------
        ValueError
            If ``layer_id`` is empty / not a non-empty string (never MERGE an
            anonymous status node — the layer_id is the uniqueness key).
        Exception
            Any driver/transaction error propagates unchanged.
        """
        if not isinstance(layer_id, str) or not layer_id:
            raise ValueError("layer_id must be a non-empty string")

        driver = self._get_driver()

        def _write(tx: Any) -> bool:
            # Single write-once CAS. ``was_off`` is computed from the value the
            # transaction observed BEFORE the COALESCE SET (coalesce(..., false)
            # treats an absent node/property as not-yet-flipped), so the returned
            # flag reflects the atomic pre-state, not a separate racy read.
            result = tx.run(
                "MERGE (s:LayerStatus {layer_id: $layer_id}) "
                "WITH s, coalesce(s.monotonic_on, false) AS was_on "
                "SET s.monotonic_on = COALESCE(s.monotonic_on, true), "
                "    s.first_record_at_iso = "
                "        COALESCE(s.first_record_at_iso, $first_record_at_iso), "
                "    s.first_record_id = "
                "        COALESCE(s.first_record_id, $first_record_id) "
                "RETURN was_on",
                layer_id=layer_id,
                first_record_at_iso=first_record_at_iso,
                first_record_id=first_record_id,
            )
            record = result.single()
            was_on = bool(record["was_on"]) if record else False
            return not was_on

        with driver.session(database=self._database) as session:
            # execute_write returns Any (the driver is untyped); _write itself is
            # bool-typed, so coerce at the boundary to keep the public contract.
            performed_flip = bool(session.execute_write(_write))

        if performed_flip:
            logger.info(
                "Persisted MONOTONIC_ON flip for layer %s (CAS winner) at %s",
                layer_id,
                first_record_at_iso,
            )
        return performed_flip

    # --- Vector search ---

    def probe_vector_index(self) -> dict[str, Any]:
        """Report whether semantic activation can actually run here.

        CR-012 PR-012d (ruling N7). ``vector_search`` cannot distinguish an
        ABSENT index from a present index that simply matched nothing — the
        driver surfaces both to a bare ``except`` identically. This probe
        separates them so the caller can raise a typed
        :class:`~graqle.core.exceptions.VectorIndexMissingError` instead of
        silently falling back to the whole graph.

        Never raises: on any driver/query failure it returns
        ``{"usable": False, "index_state": None, ...}`` with ``error`` set, so
        a health probe or ``graq doctor`` line can report the degradation
        rather than crash on it.

        Returns a dict with ``index_name``, ``database``, ``index_state``
        (``"ONLINE"`` / ``"POPULATING"`` / ``"NOT_FOUND"`` / ``None``),
        ``chunks_total``, ``chunks_embedded`` and ``usable``. ``usable`` is
        True only when the index is ONLINE **and** at least one chunk carries
        an embedding — a chunk set with zero embeddings is exactly the D1
        failure mode, where the index exists but can never match.
        """
        info: dict[str, Any] = {
            "index_name": self._vector_index_name,
            "database": self._database,
            "index_state": None,
            "chunks_total": None,
            "chunks_embedded": None,
            "usable": False,
        }
        try:
            driver = self._get_driver()
            with driver.session(database=self._database) as session:
                record = session.run(
                    "SHOW INDEXES YIELD name, state "
                    "WHERE name = $idx RETURN state",
                    idx=self._vector_index_name,
                ).single()
                info["index_state"] = record["state"] if record else "NOT_FOUND"

                counts = session.run(
                    "MATCH (c:Chunk) "
                    "RETURN count(c) AS total, "
                    "count(c.embedding) AS embedded"
                ).single()
                if counts is not None:
                    info["chunks_total"] = int(counts["total"])
                    info["chunks_embedded"] = int(counts["embedded"])
        except Exception as exc:  # noqa: BLE001 — probe must never raise
            info["error"] = str(exc)
            return info

        info["usable"] = (
            info["index_state"] == "ONLINE"
            and (info["chunks_embedded"] or 0) > 0
        )
        return info

    def vector_search(
        self,
        query_embedding: list[float],
        k: int = 20,
        max_nodes: int | None = None,
    ) -> list[tuple[str, float]]:
        """Cypher vector search on chunk embeddings → parent node IDs + scores.

        Returns list of (node_id, relevance_score) sorted by relevance desc.
        """
        driver = self._get_driver()
        max_nodes = max_nodes or k

        with driver.session(database=self._database) as session:
            result = session.run(
                "CALL db.index.vector.queryNodes($index_name, $k, $query_embedding) "
                "YIELD node AS chunk, score AS vec_score "
                "MATCH (chunk)<-[:HAS_CHUNK]-(n:CogniNode) "
                "RETURN DISTINCT n.id AS node_id, max(vec_score) AS relevance "
                "ORDER BY relevance DESC LIMIT $max_nodes",
                index_name=self._vector_index_name,
                k=k,
                query_embedding=query_embedding,
                max_nodes=max_nodes,
            )
            hits = [(str(record["node_id"]), float(record["relevance"])) for record in result]

        logger.debug("Vector search returned %d nodes (k=%d)", len(hits), k)
        return hits

    # --- Health checks ---

    def validate(self) -> bool:
        try:
            driver = self._get_driver()
            driver.verify_connectivity()
            return True
        except Exception:
            return False

    def health_check(self) -> dict[str, Any]:
        """Detailed health check for `graq doctor`."""
        info: dict[str, Any] = {"connected": False}
        try:
            driver = self._get_driver()
            driver.verify_connectivity()
            info["connected"] = True
        except Exception as exc:
            info["error"] = str(exc)
            return info

        try:
            with driver.session(database=self._database) as session:
                # Node count
                result = session.run("MATCH (n:CogniNode) RETURN count(n) AS cnt")
                info["node_count"] = result.single()["cnt"]

                # Chunk count
                result = session.run("MATCH (c:Chunk) RETURN count(c) AS cnt")
                info["chunk_count"] = result.single()["cnt"]

                # Vector index status
                result = session.run(
                    "SHOW INDEXES YIELD name, state "
                    "WHERE name = $idx RETURN state",
                    idx=self._vector_index_name,
                )
                rec = result.single()
                info["vector_index_state"] = rec["state"] if rec else "NOT_FOUND"
        except Exception as exc:
            info["detail_error"] = str(exc)

        return info

    def close(self) -> None:
        if self._driver:
            self._driver.close()
            self._driver = None
