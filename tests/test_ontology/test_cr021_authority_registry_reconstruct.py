"""CR-021 sections 5 and 6.9: authority precedence, reconstruct(), ordered-kind registry.

Offline: no database, no network. The registry-vs-consumer test (AC-12) diffs the
registry against every place that used to hard-code the ordered kinds.
"""

from __future__ import annotations

import itertools

import pytest

from graqle.governance.tamper_evidence import _assurance_write as write_path
from graqle.ontology import assurance_integrity as integrity
from graqle.ontology import assurance_ops as ops
from graqle.ontology.authority import (
    DEFAULT_AUTHORITY_ORDER,
    AuthorityError,
    AuthorityLevel,
    AuthorityOrder,
    authority_by_node,
    choose_governing,
    equal_authority_conflicts,
    governing_by_key,
)
from graqle.ontology.ordered_kinds import (
    ORDERED_KIND_REGISTRY,
    OrderedKind,
    OrderedKindError,
    OrderedKindRegistry,
)
from graqle.ontology.reconstruct import (
    ReconstructError,
    reconstruct,
    reconstruct_decision,
)

T = "2026-{m:02d}-{d:02d}T00:00:00Z"


def ts(m: int, d: int = 1) -> str:
    return T.format(m=m, d=d)


# ── ordered-kind registry (AC-12) ────────────────────────────────────────────


def test_default_registry_declares_the_two_ordered_kinds() -> None:
    assert ORDERED_KIND_REGISTRY.names() == ("SUPERSEDES", "CORRECTS")
    assert ORDERED_KIND_REGISTRY.cardinality() == {
        "SUPERSEDES": ("supersedes_in", "supersedes_out"),
        "CORRECTS": ("corrects_in", "corrects_out"),
    }


def test_every_consumer_agrees_with_the_registry() -> None:
    names = set(ORDERED_KIND_REGISTRY.names())
    props = set(ORDERED_KIND_REGISTRY.all_cardinality_props())
    # verifier
    assert set(integrity._ORDERED_KINDS) == names
    assert integrity._CARDINALITY == ORDERED_KIND_REGISTRY.cardinality()
    for name, cypher in ORDERED_KIND_REGISTRY.constraints().items():
        assert integrity.ASSURANCE_CONSTRAINTS[name] == cypher
    for name, shape in ORDERED_KIND_REGISTRY.constraint_shapes().items():
        assert integrity.ASSURANCE_CONSTRAINT_SHAPES[name] == shape
    relationship = {
        n for n, s in integrity.ASSURANCE_CONSTRAINT_SHAPES.items() if s[0].startswith("RELATIONSHIP")
    }
    assert relationship == set(ORDERED_KIND_REGISTRY.constraint_shapes())
    for p in props:
        assert f"r.{p} IS NOT NULL" in integrity._EDGES_Q
        assert f"r.{p} AS {p}" in integrity._EDGES_Q
    # ops
    assert {k.value for k in ops.ORDERED_EDGE_KINDS} == names
    assert props <= ops.RESERVED_PROPS
    # private write path
    assert set(write_path._Q_CREATE_EDGE) == names | {"*"}
    for k in ORDERED_KIND_REGISTRY:
        q = write_path._Q_CREATE_EDGE[k.name]
        assert f"r.{k.in_prop} = b.id" in q and f"r.{k.out_prop} = a.id" in q
    assert "supersedes_in" not in write_path._Q_CREATE_EDGE["*"]


def test_derived_cypher_is_unchanged_from_the_hard_coded_text() -> None:
    assert integrity.ASSURANCE_CONSTRAINTS["relates_to_supersedes_in"] == (
        "CREATE CONSTRAINT relates_to_supersedes_in IF NOT EXISTS "
        "FOR ()-[r:RELATES_TO]-() REQUIRE r.supersedes_in IS UNIQUE"
    )
    assert write_path._Q_CREATE_EDGE["CORRECTS"].endswith(
        ", r.corrects_in = b.id, r.corrects_out = a.id" + write_path._EDGE_RETURN
    )
    assert list(integrity.ASSURANCE_CONSTRAINTS) == [
        "assurance_version_unique",
        "relates_to_supersedes_in",
        "relates_to_supersedes_out",
        "relates_to_corrects_in",
        "relates_to_corrects_out",
    ]


def test_a_kind_that_does_not_embed_needs_its_own_proof() -> None:
    with pytest.raises(OrderedKindError):
        OrderedKind("NEW_KIND", "new_in", "new_out", embeds_in_shared_order=False)
    ok = OrderedKind(
        "NEW_KIND", "new_in", "new_out", embeds_in_shared_order=False, own_proof="written proof"
    )
    assert ok.own_proof


def test_registry_refuses_duplicates_collisions_and_unsafe_names() -> None:
    reg = OrderedKindRegistry()
    reg.register(OrderedKind("A_KIND", "a_in", "a_out"))
    with pytest.raises(OrderedKindError):
        reg.register(OrderedKind("A_KIND", "x_in", "x_out"))
    with pytest.raises(OrderedKindError):
        reg.register(OrderedKind("B_KIND", "a_in", "b_out"))
    for bad in ("x; DROP", "X Y", "1X", ""):
        with pytest.raises(OrderedKindError):
            OrderedKind(bad, "p_in", "p_out")
    for bad_prop in ("p-in", "P_IN", "p in", "p_in}"):
        with pytest.raises(OrderedKindError):
            OrderedKind("OK_KIND", bad_prop, "p_out")
    with pytest.raises(OrderedKindError):
        OrderedKind("OK_KIND", "same", "same")
    reg.seal()
    with pytest.raises(OrderedKindError):
        reg.register(OrderedKind("C_KIND", "c_in", "c_out"))


def test_default_registry_is_sealed() -> None:
    with pytest.raises(OrderedKindError):
        ORDERED_KIND_REGISTRY.register(OrderedKind("LATE_KIND", "late_in", "late_out"))


def test_ordering_rule_unregistered_kind_fails_closed() -> None:
    n = {"asserted_at": ts(2), "valid_from": ts(2)}
    older = {"asserted_at": ts(1), "valid_from": ts(1)}
    assert "not a registered ordered kind" in str(
        integrity.ordering_violation("GENERATED", n, older)
    )


def test_ordering_rule_matches_ruling_and_shared_order() -> None:
    new = {"asserted_at": ts(3), "valid_from": ts(3)}
    old = {"asserted_at": ts(1), "valid_from": ts(1)}
    assert integrity.ordering_violation("SUPERSEDES", new, old) is None
    assert integrity.ordering_violation("CORRECTS", new, old) is None
    # same-second CORRECTS between identical f is rejected
    assert integrity.ordering_violation("CORRECTS", new, new) is not None
    # backdated: asserted later but valid_from earlier -> SUPERSEDES refused, CORRECTS allowed
    a = {"asserted_at": ts(3), "valid_from": ts(1)}
    b = {"asserted_at": ts(2), "valid_from": ts(2)}
    assert "valid_from" in str(integrity.ordering_violation("SUPERSEDES", a, b))
    assert integrity.ordering_violation("CORRECTS", a, b) is None
    # the 2-cycle counterexample cannot be written in both directions
    assert integrity.ordering_violation("CORRECTS", b, a) is not None
    # non-canonical timestamps are violations, never compared
    assert integrity.ordering_violation("CORRECTS", {"asserted_at": "x", "valid_from": ts(1)}, old)


# ── authority (AC-5, AC-13) ──────────────────────────────────────────────────


def test_default_levels_are_named_in_the_ruled_order_with_derived_precedence() -> None:
    assert DEFAULT_AUTHORITY_ORDER == (
        "REGULATORY_SOURCE",
        "VERIFIED_INSTRUMENT",
        "GOVERNANCE_RATIFIED",
        "HUMAN_ASSERTED",
        "SYSTEM_INFERRED",
        "DRAFT",
    )
    order = AuthorityOrder()
    precs = [order.precedence(n) for n in DEFAULT_AUTHORITY_ORDER]
    assert precs == sorted(precs, reverse=True) and len(set(precs)) == 6
    assert order.precedence(AuthorityLevel.DRAFT) < order.precedence("REGULATORY_SOURCE")
    assert order.rank(None) < order.precedence("DRAFT")


def test_unknown_authority_is_an_error_never_coerced_to_draft() -> None:
    order = AuthorityOrder()
    for bad in ("regulatory_source", "SOMETHING_ELSE", "", None, 3):
        with pytest.raises(AuthorityError):
            order.validate(bad)
    with pytest.raises(AuthorityError):
        authority_by_node({"p": {"id": "p", "authority": "NOPE"}}, [_gov("n", "p")], order)


def test_a_deployment_can_extend_the_order_and_bad_orders_are_refused() -> None:
    custom = AuthorityOrder(("TOP", *DEFAULT_AUTHORITY_ORDER))
    assert custom.precedence("TOP") > custom.precedence("REGULATORY_SOURCE")
    for bad in ((), ("A", "A"), ("lower",), ("A B",)):
        with pytest.raises(AuthorityError):
            AuthorityOrder(bad)


def _gov(src: str, tgt: str) -> dict[str, str]:
    return {"source_id": src, "target_id": tgt, "kind": "GOVERNED_BY"}


def _ver(i: str, vf: int, aa: int, **extra: str) -> dict[str, str]:
    return {
        "id": i,
        "canonical_id": "c",
        "scope_key": "s",
        "valid_from": ts(vf),
        "asserted_at": ts(aa),
        **extra,
    }


def test_authority_beats_recency_then_recency_then_assertion_then_id() -> None:
    old_reg = _ver("a_old", 1, 1)
    new_draft = _ver("b_new", 5, 5)
    authority = {"a_old": "REGULATORY_SOURCE", "b_new": "DRAFT"}
    assert choose_governing([new_draft, old_reg], authority)["id"] == "a_old"
    # ungoverned ranks below any governed node
    assert choose_governing([new_draft, old_reg], {"a_old": "DRAFT"})["id"] == "a_old"
    # equal authority: latest valid_from, then latest asserted_at
    x, y = _ver("x", 2, 1), _ver("y", 3, 1)
    assert choose_governing([x, y], {})["id"] == "y"
    p, q = _ver("p", 2, 1), _ver("q", 2, 2)
    assert choose_governing([p, q], {})["id"] == "q"
    # full tie (a raw-write collision): the smallest id
    m, n = _ver("m", 2, 2), _ver("n", 2, 2)
    assert choose_governing([n, m], {})["id"] == "m"
    assert choose_governing([], {}) is None


def test_choice_is_invariant_under_row_permutation() -> None:
    rows = [_ver("r1", 2, 2), _ver("r2", 2, 2), _ver("r3", 3, 1), _ver("r4", 3, 1)]
    auth = {"r1": "HUMAN_ASSERTED", "r2": "HUMAN_ASSERTED", "r3": "HUMAN_ASSERTED"}
    chosen = {choose_governing(list(p), auth)["id"] for p in itertools.permutations(rows)}
    assert chosen == {"r3"}
    tie = [_ver("t2", 1, 1), _ver("t1", 1, 1), _ver("t3", 1, 1)]
    assert {choose_governing(list(p), {})["id"] for p in itertools.permutations(tie)} == {"t1"}


def test_candidates_missing_ordering_fields_are_refused() -> None:
    with pytest.raises(AuthorityError):
        choose_governing([{"id": "x", "valid_from": ts(1)}], {})


def test_governing_by_key_groups_per_canonical_id_and_scope() -> None:
    rows = [_ver("a1", 1, 1), _ver("a2", 2, 2), {**_ver("b1", 1, 1), "canonical_id": "d"}]
    out = governing_by_key(rows, {})
    assert {k: v["id"] for k, v in out.items()} == {("c", "s"): "a2", ("d", "s"): "b1"}


def test_authority_by_node_takes_the_highest_governing_level() -> None:
    nodes = {
        "hi": {"id": "hi", "authority": "VERIFIED_INSTRUMENT"},
        "lo": {"id": "lo", "authority": "SYSTEM_INFERRED"},
        "noauth": {"id": "noauth"},
    }
    edges = [_gov("n", "lo"), _gov("n", "hi"), _gov("m", "noauth"), _gov("k", "missing")]
    assert authority_by_node(nodes, edges) == {"n": "VERIFIED_INSTRUMENT"}


def test_equal_authority_contradiction_is_blocked_until_resolved() -> None:
    cur = {"a": {"id": "a"}, "b": {"id": "b"}, "c": {"id": "c"}}
    auth = {"a": "HUMAN_ASSERTED", "b": "HUMAN_ASSERTED", "c": "DRAFT"}
    contra = {"source_id": "b", "target_id": "a", "kind": "CONTRADICTS"}
    assert equal_authority_conflicts(cur, [contra], auth) == [("a", "b")]
    # across levels the precedence rule resolves; nothing is blocked
    assert equal_authority_conflicts(cur, [{**contra, "target_id": "c"}], auth) == []
    # a resolution event unblocks the pair
    assert equal_authority_conflicts(cur, [{**contra, "resolution_event_id": "ev1"}], auth) == []
    # two ungoverned nodes are equal
    assert equal_authority_conflicts(cur, [contra], {}) == [("a", "b")]
    # a node that is not current is not blocked
    assert equal_authority_conflicts({"a": {"id": "a"}}, [contra], auth) == []


# ── reconstruct (AC-6) ───────────────────────────────────────────────────────


def _node(i: str, cls: str, vf: tuple[int, int], aa: tuple[int, int], **extra: object) -> dict:
    return {
        "id": i,
        "assurance_type": cls,
        "canonical_id": extra.pop("canonical_id", i),
        "scope_key": "s",
        "valid_from": ts(*vf),
        "asserted_at": ts(*aa),
        **extra,
    }


def _graph() -> tuple[list[dict], list[dict]]:
    nodes = [
        _node("dec", "Decision", (3, 1), (3, 2)),
        _node("c_v1", "Claim", (1, 1), (1, 1), canonical_id="c"),
        _node("c_v2", "Claim", (2, 1), (2, 1), canonical_id="c"),
        _node("c_v3", "Claim", (2, 15), (4, 1), canonical_id="c"),  # asserted after the decision
        _node("ev", "Evidence", (1, 1), (1, 1)),
        _node("ins", "Instruction", (1, 1), (1, 1), authority="REGULATORY_SOURCE"),
        _node("old", "Claim", (1, 1), (1, 1), valid_until=ts(2, 1)),  # expired before t
        _node("unrelated", "Claim", (1, 1), (1, 1)),
    ]
    edges = [
        {"source_id": "dec", "target_id": "c_v2", "kind": "USED"},
        {"source_id": "c_v2", "target_id": "ev", "kind": "SUPPORTED_BY"},
        {"source_id": "dec", "target_id": "ins", "kind": "GOVERNED_BY"},
        {"source_id": "dec", "target_id": "old", "kind": "USED"},
        {"source_id": "c_v3", "target_id": "c_v2", "kind": "CORRECTS"},
        {"source_id": "c_v2", "target_id": "c_v1", "kind": "SUPERSEDES"},
    ]
    return nodes, edges


def _report(ok: bool):
    from graqle.ontology.assurance_integrity import IntegrityFinding, IntegrityReport

    findings = () if ok else (IntegrityFinding("NODE_DIGEST_MISMATCH", "ERROR", "c_v2", "x"),)
    return IntegrityReport(ok, findings, 1, 0, ts(3, 3))


def test_reconstruct_returns_inputs_governing_and_later_separately() -> None:
    nodes, edges = _graph()
    r = reconstruct("dec", nodes, edges, _report(True))
    assert r.valid_time == ts(3, 1) and r.transaction_time == ts(3, 2)
    assert [n["id"] for n in r.inputs] == ["c_v2", "ev", "ins"]  # old expired; c_v3 unknown then
    assert {n["id"] for n in r.governing} == {"c_v2", "ev", "ins"}
    assert [n["id"] for n in r.later] == ["c_v3"]
    assert r.verify_status == "OK" and r.verify is not None


def test_reconstruct_labels_a_failed_verify_and_never_refuses() -> None:
    nodes, edges = _graph()
    r = reconstruct("dec", nodes, edges, _report(False))
    assert r.verify_status == "NOT_OK"
    assert r.verify is not None and "NODE_DIGEST_MISMATCH" in r.verify.codes()
    assert [n["id"] for n in r.inputs] == ["c_v2", "ev", "ins"]


def test_reconstruct_says_when_verify_did_not_run() -> None:
    nodes, edges = _graph()
    r = reconstruct("dec", nodes, edges, None)
    assert r.verify is None and r.verify_status == "NOT_RUN"


def test_reconstruct_governing_version_follows_authority_over_recency() -> None:
    nodes, edges = _graph()
    # c_v1 is governed by a regulatory instruction, c_v2 is not: c_v1 governs key "c".
    nodes = [dict(n, valid_until=None) if n["id"] == "c_v1" else n for n in nodes]
    edges = [*edges, {"source_id": "c_v1", "target_id": "ins", "kind": "GOVERNED_BY"}]
    r = reconstruct("dec", nodes, edges, None)
    chosen = {(n["canonical_id"]): n["id"] for n in r.governing}
    assert chosen["c"] == "c_v1"


def test_reconstruct_is_invariant_under_row_order() -> None:
    nodes, edges = _graph()
    base = reconstruct("dec", nodes, edges, None)
    for perm in itertools.islice(itertools.permutations(nodes), 25):
        r = reconstruct("dec", list(perm), list(reversed(edges)), None)
        assert [n["id"] for n in r.inputs] == [n["id"] for n in base.inputs]
        assert [n["id"] for n in r.governing] == [n["id"] for n in base.governing]
        assert [n["id"] for n in r.later] == [n["id"] for n in base.later]


def test_reconstruct_refuses_a_missing_or_non_decision_node() -> None:
    nodes, edges = _graph()
    for bad in ("nope", "c_v1"):
        with pytest.raises(ReconstructError):
            reconstruct(bad, nodes, edges, None)
    broken = [dict(n) for n in nodes]
    broken[0]["valid_from"] = "2026-03-01"
    with pytest.raises(ReconstructError):
        reconstruct("dec", broken, edges, None)


def test_a_retracted_input_is_not_in_the_snapshot() -> None:
    nodes, edges = _graph()
    nodes = [dict(n, retracted_at=ts(3, 1)) if n["id"] == "c_v2" else n for n in nodes]
    r = reconstruct("dec", nodes, edges, None)
    assert "c_v2" not in {n["id"] for n in r.inputs}


class _Connector:
    def __init__(self, nodes: list[dict], edges: list[dict], fail: bool = False) -> None:
        self.nodes, self.edges, self.fail, self.calls = nodes, edges, fail, []

    def read_assurance_rows(self, queries):
        self.calls.append([q for q, _ in queries])
        if self.fail:
            raise RuntimeError("down")
        out = []
        for q, _ in queries:
            if "properties(n)" in q:
                out.append([{"props": n} for n in self.nodes])
            elif "resolution_event_id" in q:
                out.append(list(self.edges))
            else:
                out.append([])
        return out


def test_reconstruct_decision_verifies_first_and_labels_an_unkeyed_run() -> None:
    nodes, edges = _graph()
    conn = _Connector(nodes, edges)
    r = reconstruct_decision(conn, None, "dec")
    assert "SHOW CONSTRAINTS" in conn.calls[0][0]  # integrity pass ran before the read
    assert r.verify_status == "NOT_OK" and "VERIFIER_UNKEYED" in r.verify.codes()
    assert [n["id"] for n in r.later] == ["c_v3"]


def test_reconstruct_decision_fails_closed_when_rows_cannot_be_read() -> None:
    with pytest.raises(RuntimeError):
        reconstruct_decision(_Connector([], [], fail=True), None, "dec")
