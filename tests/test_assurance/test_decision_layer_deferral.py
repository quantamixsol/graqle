"""Outcome-sensitive deferral. Synthetic fixtures only."""

from __future__ import annotations

import pytest

from graqle.assurance.decision_layer.deferral import (
    HOLD,
    REASON_BUDGET,
    REASON_NO_DOMAIN,
    REASON_OUTCOME_DIFFERS,
    solve_with_deferral,
)
from graqle.assurance.decision_layer.schema import OntologyProvider, RuleNode
from graqle.assurance.decision_layer.solver import DENY, PERMIT, OperatorSemantics, SolverError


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


def _run(goals, rules, facts, domains, max_solves=64):
    return solve_with_deferral(goals, rules, facts, _Sem(), _Onto(), domains, max_solves)


def test_fully_known_facts_need_no_enumeration():
    rules = [RuleNode("r1", "truthy", ("a",))]
    r = _run(["r1"], rules, {"a": True}, {})
    assert r.outcome == PERMIT and r.non_decisive_unknowns == () and r.reason is None


def test_single_unknown_boundary_flips_outcome_gives_hold():
    rules = [RuleNode("r1", "truthy", ("a",))]
    r = _run(["r1"], rules, {}, {"a": [True, False]})
    assert r.outcome == HOLD and r.reason == REASON_OUTCOME_DIFFERS
    assert r.decisive_unknowns == ("a",) and r.non_decisive_unknowns == ()


def test_single_unknown_with_one_admissible_value_is_unique_decision():
    rules = [RuleNode("r1", "truthy", ("a",))]
    r = _run(["r1"], rules, {}, {"a": [True]})
    assert r.outcome == PERMIT and r.non_decisive_unknowns == ("a",)


def test_all_assignments_agree_lists_non_decisive_unknowns():
    # r1 is waived by exception ex (true), so unknown "x" cannot change PERMIT... but ex reads e first.
    rules = [RuleNode("r1", "truthy", ("x",), exceptions=("ex",)), RuleNode("ex", "truthy", ("e",))]
    r = _run(["r1"], rules, {"e": True}, {"x": [True, False]})
    assert r.outcome == PERMIT and r.non_decisive_unknowns == ()  # x never in the cone

    # Both values of "y" lead to DENY because the goal also needs a false fact.
    rules = [RuleNode("g1", "truthy", ("b",)), RuleNode("g2", "truthy", ("y",))]
    r = _run(["g1", "g2"], rules, {"b": False}, {"y": [True, False]})
    assert r.outcome == DENY and r.deciding_rules == ("g1",)


def test_unknown_in_cone_with_agreeing_values_is_non_decisive():
    rules = [RuleNode("r1", "truthy", ("a",), required_evidence=("ev",))]
    # ev absent; every admissible value of ev (None or doc) combined with a=False/True:
    # a is known False, so DENY whatever ev is.
    r = _run(["r1"], rules, {"a": False}, {"ev": [None, "doc"]})
    assert r.outcome == DENY and r.non_decisive_unknowns == ("ev",)
    assert r.decisive_unknowns == ()


def test_only_the_decisive_unknown_is_reported_decisive():
    rules = [RuleNode("g1", "truthy", ("p",)), RuleNode("g2", "truthy", ("q",))]
    r = _run(["g1", "g2"], rules, {"q": True}, {"p": [True, False]})
    assert r.outcome == HOLD and r.decisive_unknowns == ("p",)


def test_deterministic_over_100_runs():
    rules = [RuleNode("g1", "truthy", ("p",)), RuleNode("g2", "truthy", ("q",))]
    first = _run(["g1", "g2"], rules, {}, {"p": [True, False], "q": [True, False]})
    for _ in range(100):
        assert _run(["g2", "g1"], rules, {}, {"q": [True, False], "p": [True, False]}) == first


def test_missing_domain_fails_closed_to_hold():
    rules = [RuleNode("r1", "truthy", ("a",))]
    for domains in ({}, {"a": []}):
        r = _run(["r1"], rules, {}, domains)
        assert r.outcome == HOLD and r.reason == REASON_NO_DOMAIN


def test_budget_exceeded_fails_closed_to_hold():
    rules = [RuleNode("g1", "truthy", ("p",)), RuleNode("g2", "truthy", ("q",))]
    # Both values of p are true -> would be a unique PERMIT, but the enumeration is cut short.
    r = _run(["g1", "g2"], rules, {}, {"p": [True, True], "q": [True, True]}, max_solves=2)
    assert r.outcome == HOLD and r.reason == REASON_BUDGET


def test_invalid_budget_raises():
    with pytest.raises(SolverError):
        _run(["r1"], [RuleNode("r1", "truthy", ("a",))], {"a": True}, {}, max_solves=0)


def test_recursion_exhaustion_fails_closed_to_hold():
    import inspect
    import sys

    n = 60
    rules = [RuleNode(f"g{i}", "truthy", (f"f{i}",)) for i in range(n)]
    domains = {f"f{i}": [True] for i in range(n)}
    old = sys.getrecursionlimit()
    # Relative to the current stack depth so the result does not depend on the runner / Python version.
    sys.setrecursionlimit(len(inspect.stack(0)) + n // 2)
    try:
        r = _run([f"g{i}" for i in range(n)], rules, {}, domains, max_solves=10_000)
    finally:
        sys.setrecursionlimit(old)
    assert r.outcome == HOLD and r.reason == REASON_BUDGET


def test_structural_solver_errors_propagate_not_swallowed():
    with pytest.raises(SolverError):
        _run(["missing"], [RuleNode("r1", "truthy", ("a",))], {}, {"a": [True]})
