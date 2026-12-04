"""Acceptance: non-applicable rule -> claim rejected as decisive; evidence claim
without an applicable rule -> blocked; normalisation idempotent. Synthetic fixtures only."""

from __future__ import annotations

import pytest

from graqle.assurance.decision_layer.schema import RuleNode, SourceSpan, TypedRecord
from graqle.assurance.decision_layer.verification import (
    ApplicabilityEvaluator,
    Claim,
    ClaimStatus,
    NormaliserVocabulary,
    VerificationError,
    normalise_claim,
    verify_claims,
)


class _Vocab(NormaliserVocabulary):
    TABLE = {"Item A": "kind_a", "kind_a": "kind_a", "Item B": "kind_b", "kind_b": "kind_b"}

    def normalise(self, raw):
        return self.TABLE.get(raw)


class _Eval(ApplicabilityEvaluator):
    def __init__(self, table):
        self.table = table

    def applies(self, rule, records):
        v = self.table[rule.rule_id]
        if isinstance(v, Exception):
            raise v
        return v


def _rule(rid, evidence):
    return RuleNode(rule_id=rid, operator="op", operands=("x",), required_evidence=tuple(evidence))


RECORDS = (TypedRecord("r1", "thing", {"name": "a"}, SourceSpan("s", 0, 3, "abc")),)


def _verify(claims, rules, table):
    return verify_claims(claims, rules, RECORDS, _Vocab(), _Eval(table))


def test_applicable_rule_counts_claim():
    (v,) = _verify([Claim("c1", "Item A")], [_rule("r1", ["kind_a"])], {"r1": True})
    assert v.status == ClaimStatus.COUNTED and v.rule_ids == ("r1",)


def test_non_applicable_rule_rejects_claim_decisively():
    (v,) = _verify([Claim("c1", "Item A")], [_rule("r1", ["kind_a"])], {"r1": False})
    assert v.status == ClaimStatus.REJECTED and v.decisive_rejection


def test_one_applicable_among_non_applicable_still_counts():
    rules = [_rule("r1", ["kind_a"]), _rule("r2", ["kind_a"])]
    (v,) = _verify([Claim("c1", "Item A")], rules, {"r1": False, "r2": True})
    assert v.status == ClaimStatus.COUNTED and v.rule_ids == ("r2",)


def test_claim_without_any_rule_is_blocked():
    (v,) = _verify([Claim("c1", "Item B")], [_rule("r1", ["kind_a"])], {"r1": True})
    assert v.status == ClaimStatus.BLOCKED and v.reason == "NO_RULE"


def test_undetermined_is_blocked_not_rejected():
    (v,) = _verify([Claim("c1", "Item A")], [_rule("r1", ["kind_a"])], {"r1": None})
    assert v.status == ClaimStatus.BLOCKED and not v.decisive_rejection


def test_evaluator_error_fails_closed():
    (v,) = _verify([Claim("c1", "Item A")], [_rule("r1", ["kind_a"])], {"r1": RuntimeError("x")})
    assert v.status == ClaimStatus.BLOCKED and v.reason == "EVALUATOR_ERROR"


def test_unknown_claim_text_is_blocked():
    (v,) = _verify([Claim("c1", "nonsense")], [_rule("r1", ["kind_a"])], {"r1": True})
    assert v.status == ClaimStatus.BLOCKED and v.reason == "UNKNOWN_CLAIM"


def test_normalisation_is_idempotent():
    once = normalise_claim("Item A", _Vocab())
    assert normalise_claim(once, _Vocab()) == once


def test_non_idempotent_vocabulary_is_refused_and_blocks_claim():
    class Bad(NormaliserVocabulary):
        def normalise(self, raw):
            return raw + "x"

    with pytest.raises(VerificationError):
        normalise_claim("a", Bad())
    (v,) = verify_claims([Claim("c1", "a")], [_rule("r1", ["ax"])], RECORDS, Bad(), _Eval({"r1": True}))
    assert v.status == ClaimStatus.BLOCKED


def test_vocabulary_exception_fails_closed():
    class Boom(NormaliserVocabulary):
        def normalise(self, raw):
            raise ValueError("no")

    (v,) = verify_claims([Claim("c1", "a")], [], RECORDS, Boom(), _Eval({}))
    assert v.status == ClaimStatus.BLOCKED


def test_deterministic_over_runs():
    args = ([Claim("c1", "Item A"), Claim("c2", "Item B")],
            [_rule("r1", ["kind_a"])], {"r1": False})
    assert len({_verify(*args) for _ in range(20)}) == 1
