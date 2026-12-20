"""Deterministic solver. Synthetic fixtures only."""

from __future__ import annotations

import pytest

from graqle.assurance.decision_layer.schema import OntologyProvider, RuleNode, SourceSpan, TypedRecord
from graqle.assurance.decision_layer.solver import (
    DENY,
    PERMIT,
    UNDETERMINED,
    OperatorSemantics,
    SolverError,
    facts_from_records,
    solve,
)


class _Onto(OntologyProvider):
    def record_kinds(self):
        return {"thing": frozenset({"a"})}

    def operators(self):
        return frozenset({"ge", "truthy"})

    def authority_kinds(self):
        return frozenset()


class _Sem(OperatorSemantics):
    def evaluate(self, operator, values, threshold):
        if operator == "ge":
            return values[0] >= threshold
        if operator == "truthy":
            return bool(values[0])
        raise AssertionError(operator)


class _NonBool(OperatorSemantics):
    def evaluate(self, operator, values, threshold):
        return 1


def _solve(goals, rules, facts, thresholds=None, sem=None):
    return solve(goals, rules, facts, sem or _Sem(), _Onto(), thresholds or {"t": 5})


def test_permit_and_deny_basic():
    rules = [RuleNode("r1", "ge", ("x",), threshold_ref="t")]
    assert _solve(["r1"], rules, {"x": 7}).outcome == PERMIT
    d = _solve(["r1"], rules, {"x": 1})
    assert d.outcome == DENY and d.deciding_rules == ("r1",)


def test_identical_over_100_runs():
    rules = [RuleNode("r1", "ge", ("x",), threshold_ref="t"), RuleNode("r2", "truthy", ("y",))]
    facts = {"x": 9, "y": True, "unused": 3}
    first = _solve(["r2", "r1"], rules, facts)
    for _ in range(100):
        assert _solve(["r1", "r2"], rules, facts) == first


def test_only_cone_facts_are_read():
    rules = [RuleNode("r1", "truthy", ("a",)), RuleNode("r2", "truthy", ("b",))]
    d = _solve(["r1"], rules, {"a": True, "b": False, "c": 1})
    assert d.facts_read == ("a",)


def test_deny_deciding_set_excludes_unrelated_rules():
    rules = [RuleNode("good", "truthy", ("a",)), RuleNode("bad", "truthy", ("b",))]
    d = _solve(["good", "bad"], rules, {"a": True, "b": False})
    assert d.outcome == DENY and d.deciding_rules == ("bad",)


def test_deciding_set_alone_reproduces_decision():
    rules = [
        RuleNode("r1", "ge", ("x",), threshold_ref="t", exceptions=("ex",), delegation="dl"),
        RuleNode("ex", "truthy", ("e",)),
        RuleNode("dl", "truthy", ("d",)),
        RuleNode("decoy", "truthy", ("z",)),
    ]
    for facts in ({"x": 9, "e": False, "d": True, "z": False},
                  {"x": 1, "e": False, "d": True, "z": False},
                  {"x": 9, "e": False, "d": False, "z": False}):
        full = _solve(["r1"], rules, facts)
        assert "decoy" not in full.deciding_rules
        subset = [r for r in rules if r.rule_id in full.deciding_rules]
        again = _solve(["r1"], subset, {k: v for k, v in facts.items() if k in full.facts_read})
        assert (again.outcome, again.deciding_rules) == (full.outcome, full.deciding_rules)


def test_true_exception_waives_rule():
    rules = [RuleNode("r1", "ge", ("x",), threshold_ref="t", exceptions=("ex",)),
             RuleNode("ex", "truthy", ("e",))]
    d = _solve(["r1"], rules, {"e": True})  # x never read
    assert d.outcome == PERMIT and d.deciding_rules == ("ex", "r1") and d.facts_read == ("e",)


def test_required_evidence_missing_value_denies():
    rules = [RuleNode("r1", "truthy", ("a",), required_evidence=("ev",))]
    assert _solve(["r1"], rules, {"a": True, "ev": None}).outcome == DENY
    assert _solve(["r1"], rules, {"a": True, "ev": "doc"}).outcome == PERMIT


def test_unknown_fact_is_undetermined_not_guessed():
    rules = [RuleNode("r1", "truthy", ("a",))]
    d = _solve(["r1"], rules, {})
    assert d.outcome == UNDETERMINED and d.missing_facts == ("a",)


def test_facts_from_records():
    span = SourceSpan("doc", 0, 2, "ab")
    facts = facts_from_records([TypedRecord("r", "thing", {"a": 1}, span)])
    assert facts == {"r.a": 1}
    with pytest.raises(SolverError):
        facts_from_records([TypedRecord("r", "thing", {"a": 1}, span), TypedRecord("r", "thing", {"a": 2}, span)])


@pytest.mark.parametrize("rules,goals,kwargs", [
    ([RuleNode("r1", "nope", ("a",))], ["r1"], {}),                                  # operator not in ontology
    ([RuleNode("r1", "truthy", ("a",), exceptions=("r1",))], ["r1"], {}),            # cycle
    ([RuleNode("r1", "truthy", ("a",), delegation="ghost")], ["r1"], {}),            # unknown rule
    ([RuleNode("r1", "ge", ("a",), threshold_ref="missing")], ["r1"], {}),           # unresolved threshold
    ([RuleNode("r1", "truthy", ("a",)), RuleNode("r1", "truthy", ("a",))], ["r1"], {}),
    ([RuleNode("r1", "truthy", ("a",))], [], {}),                                    # no goals
    ([RuleNode("r1", "truthy", ("a",))], ["r1"], {"sem": _NonBool()}),               # non-bool operator
])
def test_structural_errors_fail_closed(rules, goals, kwargs):
    with pytest.raises(SolverError):
        _solve(goals, rules, {"a": 1}, **kwargs)
