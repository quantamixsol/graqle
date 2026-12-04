"""Explanation from the deciding set only. Synthetic fixtures only."""

from __future__ import annotations

import pytest

from graqle.assurance.decision_layer.deferral import HOLD, DeferralResult, solve_with_deferral
from graqle.assurance.decision_layer.explanation import ExplanationError, explain
from graqle.assurance.decision_layer.schema import OntologyProvider, RuleNode
from graqle.assurance.decision_layer.solver import DENY, PERMIT, OperatorSemantics


class _Onto(OntologyProvider):
    def record_kinds(self):
        return {"thing": frozenset({"a"})}

    def operators(self):
        return frozenset({"truthy"})

    def authority_kinds(self):
        return frozenset()


class _Sem(OperatorSemantics):
    def evaluate(self, operator, values, threshold):
        return bool(values[0])


def _solve(goals, rules, facts, domains=None):
    return solve_with_deferral(goals, rules, facts, _Sem(), _Onto(), domains or {}, 64)


def _render(rule):
    _render.seen.append(rule.rule_id)
    return f"rule:{rule.rule_id}"


@pytest.fixture(autouse=True)
def _reset_seen():
    _render.seen = []


def test_explanation_mentions_only_deciding_rules_with_decoy():
    rules = [RuleNode("good", "truthy", ("a",)), RuleNode("decoy", "truthy", ("b",))]
    result = _solve(["good"], rules, {"a": True, "b": True})
    exp = explain(result, rules, _render)
    assert exp.outcome == PERMIT
    assert exp.rule_ids == ("good",)
    assert exp.lines == ("rule:good",)
    assert _render.seen == ["good"]
    assert all("decoy" not in line for line in exp.lines)


def test_deny_explanation_names_only_failing_rule():
    rules = [RuleNode("g1", "truthy", ("b",)), RuleNode("g2", "truthy", ("y",)), RuleNode("decoy", "truthy", ("a",))]
    result = _solve(["g1", "g2"], rules, {"b": False, "y": True, "a": True})
    exp = explain(result, rules, _render)
    assert exp.outcome == DENY
    assert set(exp.rule_ids) == set(result.deciding_rules)
    assert "decoy" not in _render.seen


def test_hold_explains_unknowns_without_rules():
    rules = [RuleNode("r1", "truthy", ("a",))]
    result = _solve(["r1"], rules, {}, {"a": [True, False]})
    exp = explain(result, rules, _render)
    assert exp.outcome == HOLD and exp.rule_ids == () and exp.lines == ()
    assert exp.unknowns == ("a",) and exp.reason == result.reason
    assert _render.seen == []


def test_missing_deciding_rule_fails_closed():
    result = DeferralResult(PERMIT, deciding_rules=("ghost",))
    with pytest.raises(ExplanationError):
        explain(result, [RuleNode("r1", "truthy", ("a",))], _render)
    assert _render.seen == []


def test_duplicate_rule_ids_fail_closed():
    result = DeferralResult(PERMIT, deciding_rules=("r1",))
    dup = [RuleNode("r1", "truthy", ("a",)), RuleNode("r1", "truthy", ("b",))]
    with pytest.raises(ExplanationError):
        explain(result, dup, _render)
