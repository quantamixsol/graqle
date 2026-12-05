"""Deferral enumerates per the documented enumeration method. Synthetic fixtures only."""

from __future__ import annotations

from datetime import date

import pytest

from graqle.assurance.decision_layer.deferral import (
    HOLD,
    REASON_NO_DOMAIN,
    REASON_OUTCOME_DIFFERS,
    Categorical,
    Date,
    Derived,
    Numeric,
    solve_with_deferral,
    threshold_domain,
)
from graqle.assurance.decision_layer.schema import OntologyProvider, RuleNode
from graqle.assurance.decision_layer.solver import DENY, PERMIT, OperatorSemantics, SolverError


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


def _run(goals, rules, facts, domains=None, thresholds=None, fact_kinds=None):
    return solve_with_deferral(goals, rules, facts, _Sem(), _Onto(), domains or {}, 64,
                               thresholds, fact_kinds)


BAND = [RuleNode("lo", "ge", ("x",), threshold_ref="t_lo"), RuleNode("hi", "lt", ("x",), threshold_ref="t_hi")]
BAND_T = {"t_lo": 10, "t_hi": 20}


def test_threshold_domain_numeric_intervals_and_thresholds():
    assert threshold_domain([20, 10]) == (9, 10, 15.0, 20, 21)


def test_threshold_domain_integer_skips_empty_gap_and_floors():
    assert threshold_domain([10, 11, 14], integer=True) == (9, 10, 11, 12, 14, 15)


def test_threshold_domain_dates():
    d = date
    assert threshold_domain([d(2030, 1, 10), d(2030, 1, 12)]) == (
        d(2030, 1, 9), d(2030, 1, 10), d(2030, 1, 11), d(2030, 1, 12), d(2030, 1, 13))
    assert threshold_domain([d(2030, 1, 10), d(2030, 1, 11)]) == (
        d(2030, 1, 9), d(2030, 1, 10), d(2030, 1, 11), d(2030, 1, 12))


def test_threshold_domain_empty_and_mixed():
    assert threshold_domain([]) == ()
    with pytest.raises(SolverError):
        threshold_domain([1, date(2030, 1, 1)])
    with pytest.raises(SolverError):
        threshold_domain([float("nan")])
    with pytest.raises(SolverError):
        threshold_domain([True])


def test_outcome_flipping_only_inside_interval_two_extremes_miss_it():
    # PERMIT only for 10 <= x < 20: both extremes DENY, the interior PERMITs.
    shortcut = _run(["lo", "hi"], BAND, {}, domains={"x": [0, 100]}, thresholds=BAND_T)
    assert shortcut.outcome == DENY  # the two-extreme shortcut gets this wrong
    r = _run(["lo", "hi"], BAND, {}, thresholds=BAND_T, fact_kinds={"x": Numeric()})
    assert r.outcome == HOLD and r.reason == REASON_OUTCOME_DIFFERS
    assert r.decisive_unknowns == ("x",)


def test_boundary_equality_only_the_threshold_value_permits():
    rules = [RuleNode("at", "eq", ("x",), threshold_ref="t")]
    t = {"t": 10}
    assert _run(["at"], rules, {}, domains={"x": [0, 100]}, thresholds=t).outcome == DENY
    r = _run(["at"], rules, {}, thresholds=t, fact_kinds={"x": Numeric(integer=True)})
    assert r.outcome == HOLD and r.reason == REASON_OUTCOME_DIFFERS


def test_numeric_all_representatives_agree_gives_unique_outcome():
    rules = [RuleNode("lo", "ge", ("x",), threshold_ref="t_lo")]
    r = _run(["lo"], rules, {"x": 50}, thresholds=BAND_T, fact_kinds={"x": Numeric()})
    assert r.outcome == PERMIT and r.non_decisive_unknowns == ()


def test_date_boundary_day_is_enumerated():
    rules = [RuleNode("on", "eq", ("d",), threshold_ref="t")]
    t = {"t": date(2030, 6, 1)}
    r = _run(["on"], rules, {}, thresholds=t, fact_kinds={"d": Date()})
    assert r.outcome == HOLD and r.decisive_unknowns == ("d",)


def test_date_interior_day_is_enumerated():
    rules = [RuleNode("a", "ge", ("d",), threshold_ref="t1"), RuleNode("b", "lt", ("d",), threshold_ref="t2")]
    t = {"t1": date(2030, 1, 1), "t2": date(2030, 1, 9)}
    r = _run(["a", "b"], rules, {}, thresholds=t, fact_kinds={"d": Date()})
    assert r.outcome == HOLD


def test_categorical_every_category_is_enumerated():
    rules = [RuleNode("c", "is_cat", ("k",), threshold_ref="t")]
    t = {"t": "gamma"}
    # The old shortcut of trying only the first and last category misses "gamma".
    assert _run(["c"], rules, {}, domains={"k": ["alpha", "delta"]}, thresholds=t).outcome == DENY
    r = _run(["c"], rules, {}, thresholds=t,
             fact_kinds={"k": Categorical(("alpha", "beta", "gamma", "delta"))})
    assert r.outcome == HOLD and r.decisive_unknowns == ("k",)


def test_undetermined_derived_fact_enumerates_the_undetermined_case():
    rules = [RuleNode("r", "truthy", ("a",), required_evidence=("ev",))]
    facts = {"a": True}
    # Determined alternatives only: unique PERMIT, which ignores that ev may be undetermined.
    assert _run(["r"], rules, facts, domains={"ev": ["doc"]}).outcome == PERMIT
    r = _run(["r"], rules, facts, fact_kinds={"ev": Derived(("doc",))})
    assert r.outcome == HOLD and r.decisive_unknowns == ("ev",)


def test_derived_undetermined_case_agreeing_is_non_decisive():
    rules = [RuleNode("r", "truthy", ("a",), required_evidence=("ev",))]
    r = _run(["r"], rules, {"a": False}, fact_kinds={"ev": Derived(("doc",))})
    assert r.outcome == DENY and r.non_decisive_unknowns == ("ev",)


def test_no_thresholds_for_numeric_fact_fails_closed():
    rules = [RuleNode("r", "truthy", ("x",))]
    r = _run(["r"], rules, {}, fact_kinds={"x": Numeric()})
    assert r.outcome == HOLD and r.reason == REASON_NO_DOMAIN


def test_empty_categories_fail_closed():
    rules = [RuleNode("r", "truthy", ("k",))]
    r = _run(["r"], rules, {}, fact_kinds={"k": Categorical(())})
    assert r.outcome == HOLD and r.reason == REASON_NO_DOMAIN


def test_kind_threshold_mismatch_raises():
    with pytest.raises(SolverError):
        _run(["lo", "hi"], BAND, {}, thresholds=BAND_T, fact_kinds={"x": Date()})
    with pytest.raises(SolverError):
        _run(["lo", "hi"], BAND, {}, thresholds={"t_lo": "a", "t_hi": "b"}, fact_kinds={"x": Numeric()})


def test_unresolved_threshold_reference_raises():
    with pytest.raises(SolverError):
        _run(["lo", "hi"], BAND, {}, thresholds={"t_lo": 10}, fact_kinds={"x": Numeric()})


def test_fact_in_domains_and_fact_kinds_raises():
    with pytest.raises(SolverError):
        _run(["lo", "hi"], BAND, {}, domains={"x": [1]}, thresholds=BAND_T, fact_kinds={"x": Numeric()})


def test_unknown_fact_kind_raises():
    with pytest.raises(SolverError):
        _run(["lo", "hi"], BAND, {}, thresholds=BAND_T, fact_kinds={"x": "numeric"})


def test_deterministic_over_100_runs():
    first = _run(["lo", "hi"], BAND, {}, thresholds=BAND_T, fact_kinds={"x": Numeric()})
    for _ in range(100):
        assert _run(["hi", "lo"], BAND, {}, thresholds=BAND_T, fact_kinds={"x": Numeric()}) == first
