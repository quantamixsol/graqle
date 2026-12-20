"""Ontology interface, typed records, unevidenced-authority rejection. Synthetic fixtures only."""

from __future__ import annotations

import subprocess
import sys

import pytest

from graqle.assurance.decision_layer.schema import (
    AuthorityClaim,
    OntologyError,
    OntologyProvider,
    RuleNode,
    SchemaError,
    SourceSpan,
    TypedRecord,
    validate_records,
    validate_rule,
)


class _Onto(OntologyProvider):
    def record_kinds(self):
        return {"thing": frozenset({"a"}), "grant": frozenset()}

    def operators(self):
        return frozenset({"op1"})

    def authority_kinds(self):
        return frozenset({"grant"})


class _BrokenOnto(_Onto):
    def record_kinds(self):
        raise RuntimeError("boom")


def _span(text="xx holder may do zz"):
    return SourceSpan("doc", 0, len(text), text)


def _grant(rid, evidence=("may do zz",), parent=None, kind="grant"):
    return TypedRecord(rid, kind, {}, _span(),
                       AuthorityClaim("h", "p", tuple(evidence), parent))


def _codes(res):
    return {v.subject_id: v.code for v in res.violations}


def test_evidenced_authority_accepted():
    res = validate_records([_grant("g1")], _Onto())
    assert res.ok and [r.record_id for r in res.accepted] == ["g1"]


def test_unevidenced_authority_rejected():
    res = validate_records([_grant("g1", evidence=("not in span",))], _Onto())
    assert _codes(res) == {"g1": "UNEVIDENCED_AUTHORITY"} and not res.accepted


def test_authority_kind_without_claim_rejected():
    rec = TypedRecord("g1", "grant", {}, _span())
    assert _codes(validate_records([rec], _Onto())) == {"g1": "UNEVIDENCED_AUTHORITY"}


def test_empty_evidence_rejected():
    assert _codes(validate_records([_grant("g1", evidence=())], _Onto())) == {"g1": "UNEVIDENCED_AUTHORITY"}


def test_non_authority_kind_asserting_authority_needs_evidence():
    rec = TypedRecord("t1", "thing", {"a": 1}, _span(), AuthorityClaim("h", "p", ("bogus",)))
    assert _codes(validate_records([rec], _Onto())) == {"t1": "UNEVIDENCED_AUTHORITY"}


def test_evidenced_delegation_chain_accepted():
    res = validate_records([_grant("g1"), _grant("g2", parent="g1")], _Onto())
    assert res.ok and len(res.accepted) == 2


def test_delegation_from_rejected_parent_rejected():
    res = validate_records([_grant("g1", evidence=("nope",)), _grant("g2", parent="g1")], _Onto())
    assert _codes(res) == {"g1": "UNEVIDENCED_AUTHORITY", "g2": "BROKEN_DELEGATION"}
    assert not res.accepted


def test_missing_delegator_rejected():
    assert _codes(validate_records([_grant("g2", parent="ghost")], _Onto())) == {"g2": "BROKEN_DELEGATION"}


def test_delegation_cycle_rejected():
    res = validate_records([_grant("g1", parent="g2"), _grant("g2", parent="g1")], _Onto())
    assert set(_codes(res)) == {"g1", "g2"} and not res.accepted


def test_overlong_delegation_chain_rejected_not_recursion_error():
    n = 5000
    chain = [_grant(f"g{i}", parent=f"g{i - 1}" if i else None) for i in range(n)]
    res = validate_records(list(reversed(chain)), _Onto())  # tip first forces deep recursion
    codes = _codes(res)
    assert codes[f"g{n - 1}"] == "BROKEN_DELEGATION"
    assert "g0" not in codes and any(r.record_id == "g0" for r in res.accepted)


@pytest.mark.parametrize(("n", "root_accepted"), [(199, True), (200, True), (201, False)])
def test_delegation_depth_boundary(n: int, root_accepted: bool):
    # Chain of n records; the tip is listed first so the walk starts at the deepest end.
    chain = [_grant(f"g{i}", parent=f"g{i - 1}" if i else None) for i in range(n)]
    res = validate_records(list(reversed(chain)), _Onto())
    codes = _codes(res)
    assert ("g0" not in codes) is root_accepted
    if root_accepted:
        assert res.ok and len(res.accepted) == n
    else:
        assert codes["g0"] == "BROKEN_DELEGATION" and codes[f"g{n - 1}"] == "BROKEN_DELEGATION"


def test_unknown_kind_and_missing_field_explicit():
    recs = [TypedRecord("u", "nope", {}, _span()), TypedRecord("m", "thing", {}, _span())]
    assert _codes(validate_records(recs, _Onto())) == {"u": "UNKNOWN_KIND", "m": "MISSING_FIELD"}


def test_duplicate_id_flagged():
    res = validate_records([_grant("g1"), _grant("g1")], _Onto())
    assert any(v.code == "DUPLICATE_ID" for v in res.violations)


def test_broken_ontology_fails_closed():
    with pytest.raises(OntologyError):
        validate_records([_grant("g1")], _BrokenOnto())


def test_span_length_mismatch_is_schema_error():
    with pytest.raises(SchemaError):
        SourceSpan("doc", 0, 5, "abc")
    with pytest.raises(SchemaError):
        SourceSpan("doc", 3, 1, "")


def test_record_requires_span():
    with pytest.raises(SchemaError):
        TypedRecord("r", "thing", {}, None)  # type: ignore[arg-type]


def test_rule_validation():
    ok = RuleNode("r1", "op1", ("f",), threshold_ref="T")
    assert validate_rule(ok, _Onto()) == ()
    bad = RuleNode("r2", "zzz", ())
    assert {v.code for v in validate_rule(bad, _Onto())} == {"UNKNOWN_OPERATOR", "BAD_RULE"}
    lit = RuleNode("r3", "op1", ("f",), threshold_ref=5)  # type: ignore[arg-type]
    assert [v.code for v in validate_rule(lit, _Onto())] == ["BAD_RULE"]


def test_layer_not_imported_by_assurance_root():
    code = ("import sys, graqle.assurance; "
            "sys.exit(1 if 'graqle.assurance.decision_layer' in sys.modules else 0)")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0
