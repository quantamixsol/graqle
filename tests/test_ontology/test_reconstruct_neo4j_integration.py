"""CR-021 AC-6 live proof: ``reconstruct_decision`` against a SCRATCH Neo4j Community Edition.

Runs the real ``_NODES_Q`` / ``_EDGES_Q`` Cypher (graqle/ontology/reconstruct.py)
on a small decision trail written through the SDK write path, and checks the
ordered trail, authority-governed inputs, the ``later`` set and the verify label.
CI has no Neo4j, so these SKIP there; a skip is not a pass.

Safety is inherited from the CR-016 live module: the fixture wipes the database,
refuses port 7687 (shared DBMS) and any non-community server.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from graqle.connectors.neo4j import Neo4jConnector
from graqle.governance.tamper_evidence.kg_persist import Neo4jBatchPersister
from graqle.ontology.assurance import EdgeKind
from graqle.ontology.assurance_ops import AssuranceOp
from graqle.ontology.reconstruct import ReconstructError, reconstruct_decision

sys.path.insert(0, str(Path(__file__).parent))
from _assurance_write_fixtures import KEYRING, SCOPE, claim_op, edge_op  # noqa: E402
from test_assurance_neo4j_integration import _raw, ce, persister  # noqa: E402,F401

pytestmark = pytest.mark.integration

T1 = ("2026-09-01T00:00:00Z", "2026-09-01T00:00:00Z")
T2 = ("2026-09-02T00:00:00Z", "2026-09-02T00:00:00Z")
DEC_T = "2026-09-03T00:00:00Z"
DEC_TX = "2026-09-03T12:00:00Z"
LATER = ("2026-09-02T12:00:00Z", "2026-09-05T00:00:00Z")  # asserted after the decision


def _instruction(node_id: str, authority: str) -> AssuranceOp:
    return AssuranceOp.create_node(
        {
            "id": node_id,
            "assurance_type": "Instruction",
            "lifecycle_status": "ACTIVE",
            "valid_from": T1[0],
            "asserted_at": T1[1],
            "scope_key": SCOPE,
            "canonical_id": node_id,
            "instruction_id": node_id,
            "authority": authority,
            "precedence": 1,
            "scope": "s",
            "effective_time": T1[0],
            "status": "ACTIVE",
            "prov_event_id": "pev_test",
        }
    )


def _decision() -> AssuranceOp:
    return AssuranceOp.create_node(
        {
            "id": "dec",
            "assurance_type": "Decision",
            "lifecycle_status": "ACTIVE",
            "valid_from": DEC_T,
            "asserted_at": DEC_TX,
            "scope_key": SCOPE,
            "canonical_id": "dec",
            "decision_id": "dec",
            "alternatives": ["a", "b"],
            "gate_outcome": "ALLOW",
            "score_vector_json": "{}",
            "residual_risk": 0.1,
            "status": "ACTIVE",
            "prov_event_id": "pev_test",
        }
    )


def _trail(persister: Neo4jBatchPersister) -> None:
    persister.persist_assurance_ops(
        [
            claim_op("c_v1", "cid-x", *T1),
            claim_op("c_v2", "cid-x", *T2),
            claim_op("c_ev", "cid-ev", *T1),
            claim_op("c_v3", "cid-x", *LATER),
            _instruction("ins", "REGULATORY_SOURCE"),
            _decision(),
            edge_op("c_v2", "c_v1", EdgeKind.SUPERSEDES),
            edge_op("c_v3", "c_v2", EdgeKind.CORRECTS),
            edge_op("c_v2", "c_ev", EdgeKind.SUPPORTED_BY),
            edge_op("dec", "c_v2", EdgeKind.DERIVED_FROM),
            edge_op("dec", "ins", EdgeKind.GOVERNED_BY),
        ]
    )


def test_reconstruct_decision_runs_the_real_cypher_and_returns_the_ordered_trail(
    ce: Neo4jConnector, persister: Neo4jBatchPersister
) -> None:
    _trail(persister)
    r = reconstruct_decision(ce, KEYRING, "dec")
    assert r.verify_status == "OK", r.verify
    assert (r.valid_time, r.transaction_time) == (DEC_T, DEC_TX)
    assert [n["id"] for n in r.inputs] == ["c_ev", "c_v2", "ins"]
    assert {n["id"] for n in r.governing} == {"c_ev", "c_v2", "ins"}
    assert [n["id"] for n in r.later] == ["c_v3"]  # asserted after t_tx: kept apart
    ins = next(n for n in r.inputs if n["id"] == "ins")
    assert ins["authority"] == "REGULATORY_SOURCE"


def test_reconstruct_decision_labels_a_raw_tamper_and_keeps_the_trail(
    ce: Neo4jConnector, persister: Neo4jBatchPersister
) -> None:
    _trail(persister)
    _raw(ce, "MATCH (n {id:'c_v2'}) SET n.asserted_at = '2026-08-01T00:00:00Z'")
    r = reconstruct_decision(ce, KEYRING, "dec")
    assert r.verify_status == "NOT_OK"
    assert "NODE_DIGEST_MISMATCH" in r.verify.codes()
    assert [n["id"] for n in r.inputs] == ["c_ev", "c_v2", "ins"]


def test_reconstruct_decision_without_a_keyring_is_labelled_not_ok(
    ce: Neo4jConnector, persister: Neo4jBatchPersister
) -> None:
    _trail(persister)
    r = reconstruct_decision(ce, None, "dec")
    assert r.verify_status == "NOT_OK" and "VERIFIER_UNKEYED" in r.verify.codes()
    assert [n["id"] for n in r.later] == ["c_v3"]


def test_reconstruct_decision_refuses_a_non_decision(
    ce: Neo4jConnector, persister: Neo4jBatchPersister
) -> None:
    _trail(persister)
    with pytest.raises(ReconstructError):
        reconstruct_decision(ce, KEYRING, "c_v2")
