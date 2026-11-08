"""Decision reconstruction: what was known, and authoritative, at decision time (CR-021 section 5.4).

``reconstruct`` is a private helper until the benchmark that measures it has
reported (CR-021 open question 3); it is deliberately not re-exported from
``graqle.ontology``.

For a Decision node ``d`` it answers, in one deterministic result:

* the valid time ``t = d.valid_from`` and the transaction time
  ``t_tx = d.asserted_at`` (what the system knew when it decided);
* the as-of snapshot: assurance nodes that are current at ``(t, t_tx)`` with
  both intervals half-open;
* the inputs: snapshot nodes reachable from ``d`` through ``USED``,
  ``DERIVED_FROM``, ``SUPPORTED_BY`` and ``GOVERNED_BY`` edges;
* the governing version of every ``(canonical_id, scope_key)`` among the
  inputs, by the authority rule of :mod:`graqle.ontology.authority`;
* the integrity report, attached, and a ``verify_status`` label;
* the ``later`` set: nodes asserted after ``t_tx`` that SUPERSEDE or CORRECT an
  input, kept apart so what changed afterwards never mixes with what was known.

A reconstruction whose integrity result is not OK is labelled, not refused (the
audit trail stays). When no integrity report was supplied the result says so
(``verify_status == "NOT_RUN"``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from graqle.ontology.assurance import _parse_iso_utc, covers
from graqle.ontology.assurance_integrity import (
    IntegrityKeyring,
    IntegrityReport,
    verify_assurance_integrity,
)
from graqle.ontology.authority import (
    AuthorityOrder,
    authority_by_node,
    governing_by_key,
)

__all__ = ["Reconstruction", "ReconstructError", "reconstruct", "reconstruct_decision"]

_INPUT_KINDS = frozenset({"USED", "DERIVED_FROM", "SUPPORTED_BY", "GOVERNED_BY"})
_LATER_KINDS = frozenset({"SUPERSEDES", "CORRECTS"})

_NODES_Q = "MATCH (n:CogniNode) WHERE n.assurance_type IS NOT NULL RETURN properties(n) AS props"
_EDGES_Q = (
    "MATCH (a:CogniNode)-[r:RELATES_TO]->(b:CogniNode) "
    "WHERE a.assurance_type IS NOT NULL AND b.assurance_type IS NOT NULL "
    "RETURN a.id AS source_id, b.id AS target_id, r.kind AS kind, "
    "r.resolution_event_id AS resolution_event_id"
)


class ReconstructError(ValueError):
    """The decision cannot be reconstructed (missing, wrong class, malformed times)."""


@dataclass(frozen=True)
class Reconstruction:
    decision: Mapping[str, Any]
    valid_time: str
    transaction_time: str
    inputs: tuple[Mapping[str, Any], ...]
    governing: tuple[Mapping[str, Any], ...]
    later: tuple[Mapping[str, Any], ...]
    verify: IntegrityReport | None
    #: ``OK``, ``NOT_OK`` (findings attached) or ``NOT_RUN`` (no report supplied)
    verify_status: str


def reconstruct(
    decision_id: str,
    nodes: Iterable[Mapping[str, Any]],
    edges: Iterable[Mapping[str, Any]],
    verify: IntegrityReport | None,
    order: AuthorityOrder | None = None,
) -> Reconstruction:
    """Reconstruct ``decision_id`` from node property maps and edge maps.

    ``edges`` carry ``source_id``, ``target_id`` and ``kind``. ``verify`` is the
    result of :func:`~graqle.ontology.assurance_integrity.verify_assurance_integrity`
    run for this reconstruction, or ``None`` if it was not run.
    """
    by_id = {str(n["id"]): n for n in nodes}
    edge_rows = [dict(e) for e in edges]
    d = by_id.get(decision_id)
    if d is None or d.get("assurance_type") != "Decision":
        raise ReconstructError(f"{decision_id!r} is not a Decision node")
    try:
        t_tx = str(d["asserted_at"])
        t = str(d["valid_from"])
        at, at_tx = _parse_iso_utc(t), _parse_iso_utc(t_tx)
    except (KeyError, ValueError) as exc:
        raise ReconstructError("decision has no canonical valid_from/asserted_at") from exc

    snapshot = {i: n for i, n in by_id.items() if covers(n, at, at_tx)}

    outgoing: dict[str, list[str]] = {}
    for e in edge_rows:
        if e.get("kind") in _INPUT_KINDS:
            outgoing.setdefault(str(e["source_id"]), []).append(str(e["target_id"]))
    seen: set[str] = set()
    stack = [decision_id]
    while stack:
        cur = stack.pop()
        for nxt in outgoing.get(cur, ()):
            if nxt in snapshot and nxt not in seen and nxt != decision_id:
                seen.add(nxt)
                stack.append(nxt)
    inputs = tuple(snapshot[i] for i in sorted(seen))

    ord_ = order or AuthorityOrder()
    authority_of = authority_by_node(snapshot, edge_rows, ord_)
    keys = {(str(n.get("canonical_id") or n["id"]), str(n.get("scope_key"))) for n in inputs}
    candidates = [
        n
        for n in snapshot.values()
        if (str(n.get("canonical_id") or n["id"]), str(n.get("scope_key"))) in keys
    ]
    chosen = governing_by_key(candidates, authority_of, ord_)
    governing = tuple(chosen[k] for k in sorted(chosen))

    input_ids = {str(n["id"]) for n in inputs}
    later_ids = {
        str(e["source_id"])
        for e in edge_rows
        if e.get("kind") in _LATER_KINDS
        and str(e["target_id"]) in input_ids
        and str(e["source_id"]) in by_id
        and str(by_id[str(e["source_id"])].get("asserted_at", "")) > t_tx
    }
    later = tuple(by_id[i] for i in sorted(later_ids))

    status = "NOT_RUN" if verify is None else ("OK" if verify.ok else "NOT_OK")
    return Reconstruction(d, t, t_tx, inputs, governing, later, verify, status)


def reconstruct_decision(
    connector: Any,
    keyring: IntegrityKeyring | None,
    decision_id: str,
    order: AuthorityOrder | None = None,
) -> Reconstruction:
    """Verify the assurance subgraph first (synchronously), then reconstruct.

    The integrity pass runs unscoped so the bounded claim applies in full. A
    failed read raises: a reconstruction is never built from rows that were not
    read.
    """
    report = verify_assurance_integrity(connector, keyring)
    node_rows, edge_rows = connector.read_assurance_rows([(_NODES_Q, {}), (_EDGES_Q, {})])
    return reconstruct(
        decision_id,
        [dict(r["props"]) for r in node_rows],
        [dict(r) for r in edge_rows],
        report,
        order,
    )
