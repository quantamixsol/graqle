"""Solver parity with the deferral enumeration method. Synthetic fixtures only.

The same cases as test_decision_layer_enumeration.py (interval flip, boundary equality,
undetermined derived fact, date, categorical) run directly through ``solve`` at each
representative value the enumeration method produces. The solver must return the expected
result for every one of them, so the deferral layer can rely on it.
"""

from __future__ import annotations

from datetime import date

from graqle.assurance.decision_layer.deferral import threshold_domain
from graqle.assurance.decision_layer.schema import OntologyProvider, RuleNode
from graqle.assurance.decision_layer.solver import (
    DENY,
    PERMIT,
    UNDETERMINED,
    OperatorSemantics,
    solve,
)


class _Onto(OntologyProvider):
    def record_kinds(self):
        return {"thing": frozenset({"a"})}

    def operators(self):
        return frozenset({"ge", "lt", "eq", "truthy", "is_cat"})

    def authority_kinds(self):
        return frozenset()


class _Sem(OperatorSemantics):
    def evaluate(self, operator, values, threshold):
        v = values[0]
        return {
            "ge": lambda: v >= threshold,
            "lt": lambda: v < threshold,
            "eq": lambda: v == threshold,
            "truthy": lambda: bool(v),
            "is_cat": lambda: v == threshold,
        }[operator]()


def _solve(goals, rules, facts, thresholds=None):
    return solve(goals, rules, facts, _Sem(), _Onto(), thresholds)


BAND = [RuleNode("lo", "ge", ("x",), threshold_ref="t_lo"), RuleNode("hi", "lt", ("x",), threshold_ref="t_hi")]
BAND_T = {"t_lo": 10, "t_hi": 20}


def test_interval_flip_solver_result_at_every_representative():
    outcomes = {v: _solve(["lo", "hi"], BAND, {"x": v}, BAND_T).outcome
                for v in threshold_domain([10, 20])}
    assert outcomes == {9: DENY, 10: PERMIT, 15.0: PERMIT, 20: DENY, 21: DENY}


def test_interval_flip_two_extremes_agree_but_interior_differs():
    assert _solve(["lo", "hi"], BAND, {"x": 0}, BAND_T).outcome == DENY
    assert _solve(["lo", "hi"], BAND, {"x": 100}, BAND_T).outcome == DENY
    assert _solve(["lo", "hi"], BAND, {"x": 15}, BAND_T).outcome == PERMIT


def test_interval_flip_absent_fact_is_undetermined_naming_the_fact():
    d = _solve(["lo", "hi"], BAND, {}, BAND_T)
    assert d.outcome == UNDETERMINED and d.missing_facts == ("x",)


def test_boundary_equality_only_the_threshold_value_permits():
    rules = [RuleNode("at", "eq", ("x",), threshold_ref="t")]
    t = {"t": 10}
    got = {v: _solve(["at"], rules, {"x": v}, t).outcome for v in threshold_domain([10], integer=True)}
    assert got == {9: DENY, 10: PERMIT, 11: DENY}


def test_undetermined_derived_fact_none_blocks_and_determined_permits():
    rules = [RuleNode("r", "truthy", ("a",), required_evidence=("ev",))]
    assert _solve(["r"], rules, {"a": True, "ev": "doc"}).outcome == PERMIT
    # The undetermined case (None) fails the required evidence: DENY, never PERMIT.
    assert _solve(["r"], rules, {"a": True, "ev": None}).outcome == DENY
    d = _solve(["r"], rules, {"a": True})
    assert d.outcome == UNDETERMINED and d.missing_facts == ("ev",)


def test_derived_undetermined_case_agrees_when_rule_already_false():
    rules = [RuleNode("r", "truthy", ("a",), required_evidence=("ev",))]
    for ev in (None, "doc"):
        assert _solve(["r"], rules, {"a": False, "ev": ev}).outcome == DENY


def test_date_boundary_and_interior_days():
    on = [RuleNode("on", "eq", ("d",), threshold_ref="t")]
    day = date(2030, 6, 1)
    got = {v: _solve(["on"], on, {"d": v}, {"t": day}).outcome for v in threshold_domain([day])}
    assert got == {date(2030, 5, 31): DENY, day: PERMIT, date(2030, 6, 2): DENY}

    band = [RuleNode("a", "ge", ("d",), threshold_ref="t1"), RuleNode("b", "lt", ("d",), threshold_ref="t2")]
    t = {"t1": date(2030, 1, 1), "t2": date(2030, 1, 9)}
    got = {v: _solve(["a", "b"], band, {"d": v}, t).outcome for v in threshold_domain(list(t.values()))}
    assert got[date(2030, 1, 1)] == PERMIT and got[date(2030, 1, 2)] == PERMIT
    assert got[date(2029, 12, 31)] == DENY and got[date(2030, 1, 9)] == DENY
    assert got[date(2030, 1, 10)] == DENY


def test_categorical_every_category_evaluated():
    rules = [RuleNode("c", "is_cat", ("k",), threshold_ref="t")]
    got = {k: _solve(["c"], rules, {"k": k}, {"t": "gamma"}).outcome
           for k in ("alpha", "beta", "gamma", "delta")}
    assert got == {"alpha": DENY, "beta": DENY, "gamma": PERMIT, "delta": DENY}


def test_solver_is_deterministic_over_100_runs():
    first = _solve(["lo", "hi"], BAND, {"x": 15}, BAND_T)
    for _ in range(100):
        assert _solve(["hi", "lo"], BAND, {"x": 15}, BAND_T) == first
