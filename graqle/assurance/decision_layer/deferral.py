"""Outcome-sensitive deferral: HOLD only when the outcome changes.

When the solver cannot decide because facts in the cone of the deciding rules are
absent, this module enumerates the admissible values of those facts and re-solves:

  * the outcome differs across the admissible assignments -> ``HOLD`` and the decisive
    unknowns are listed;
  * every assignment gives the same outcome -> that unique outcome, with the unknowns that
    were enumerated reported as non-decisive.

Admissible values come from the caller (``domains``); the SDK holds no defaults. Only facts
the solver actually asks for are enumerated (the cone), one branch at a time.

Instead of a hand-picked ``domains`` entry the caller may declare how an unknown fact is
enumerated (``fact_kinds``), following the filed enumeration method:

  * ``Numeric``: one representative value from every interval the thresholds of the rules
    reading the fact create, plus each threshold value itself (two extreme values are not
    enough: an outcome can flip inside an interval, or exactly at a threshold);
  * ``Date``: the same, over calendar days (representatives per interval, boundary dates);
  * ``Categorical``: every category;
  * ``Derived``: the undetermined case (``None``) plus each determined alternative.

Fail closed: an unknown with no supplied domain, or an enumeration that would exceed
``max_solves``, yields ``HOLD`` with a ``reason``; the unique outcome is never guessed.
"""

# -- graqle:intelligence --
# module: graqle.assurance.decision_layer.deferral
# risk: LOW (impact radius: 0 modules -- new file, no existing callers)
# dependencies: dataclasses, graqle.assurance.decision_layer.schema, graqle.assurance.decision_layer.solver
# constraints: never imported when DagSettings.decision_layer is off
# -- /graqle:intelligence --

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Mapping, Sequence, Union

from graqle.assurance.decision_layer.schema import OntologyProvider, RuleNode
from graqle.assurance.decision_layer.solver import (
    UNDETERMINED,
    OperatorSemantics,
    SolverError,
    solve,
)

__all__ = [
    "HOLD",
    "REASON_BUDGET",
    "REASON_NO_DOMAIN",
    "REASON_OUTCOME_DIFFERS",
    "Categorical",
    "Date",
    "DeferralResult",
    "Derived",
    "Numeric",
    "resolve_fact_domains",
    "solve_with_deferral",
    "threshold_domain",
]

HOLD = "HOLD"
REASON_OUTCOME_DIFFERS = "outcome_differs"
REASON_NO_DOMAIN = "no_domain"
REASON_BUDGET = "budget_exceeded"


@dataclass(frozen=True, slots=True)
class Numeric:
    """Numeric unknown; ``integer`` restricts representatives to whole numbers."""

    integer: bool = False


@dataclass(frozen=True, slots=True)
class Date:
    """Calendar-date unknown (``datetime.date``), enumerated at day granularity."""


@dataclass(frozen=True, slots=True)
class Categorical:
    """Unknown with a closed set of categories; every category is enumerated."""

    categories: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class Derived:
    """Derived unknown: the undetermined case (``None``) plus each determined alternative."""

    alternatives: tuple[object, ...]


FactKind = Union[Numeric, Date, Categorical, Derived]


def _is_number(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _unique(values: Sequence[object]) -> list[object]:
    out: list[object] = []
    for v in values:
        if not any(type(v) is type(o) and v == o for o in out):
            out.append(v)
    return out


def threshold_domain(thresholds: Sequence[object], *, integer: bool = False) -> tuple[object, ...]:
    """Representatives of the intervals the thresholds create, plus the thresholds themselves.

    Ascending order: one value below the lowest threshold, each threshold, one value inside
    each gap between neighbouring thresholds, one value above the highest. Numbers or
    ``datetime.date`` values only (not mixed). Gaps with no admissible value (adjacent days,
    adjacent integers when ``integer``) contribute nothing. No thresholds -> empty.
    """
    ts = list(thresholds)
    if not ts:
        return ()
    if all(type(t) is date for t in ts):
        one: object = timedelta(days=1)
        pick = lambda a, b: a + one if a + one < b else None  # noqa: E731
        low, high = (lambda t: t - one), (lambda t: t + one)
    elif all(_is_number(t) for t in ts):
        if integer:
            pick = lambda a, b: math.floor(a) + 1 if math.floor(a) + 1 < b else None  # noqa: E731
            low, high = (lambda t: math.ceil(t) - 1), (lambda t: math.floor(t) + 1)
        else:
            pick = lambda a, b: (a + b) / 2 if a < (a + b) / 2 < b else None  # noqa: E731
            low, high = (lambda t: t - 1), (lambda t: t + 1)
    else:
        raise SolverError("thresholds must be all finite numbers or all dates")
    ts = sorted(set(ts))
    out: list[object] = [low(ts[0]), ts[0]]
    for a, b in zip(ts, ts[1:]):
        mid = pick(a, b)
        if mid is not None:
            out.append(mid)
        out.append(b)
    out.append(high(ts[-1]))
    return tuple(out)


def resolve_fact_domains(rules: Sequence[RuleNode], thresholds: Mapping[str, object] | None,
                         fact_kinds: Mapping[str, FactKind]) -> dict[str, tuple[object, ...]]:
    """Turn declared fact kinds into enumeration domains (deterministic, sorted by fact name)."""
    out: dict[str, tuple[object, ...]] = {}
    for name in sorted(fact_kinds):
        kind = fact_kinds[name]
        if isinstance(kind, Categorical):
            out[name] = tuple(_unique(kind.categories))
        elif isinstance(kind, Derived):
            out[name] = tuple(_unique((None, *kind.alternatives)))
        elif isinstance(kind, (Numeric, Date)):
            values: list[object] = []
            for rule in rules:
                if name in rule.operands and rule.threshold_ref is not None:
                    if rule.threshold_ref not in (thresholds or {}):
                        raise SolverError(f"unresolved threshold reference {rule.threshold_ref!r}")
                    values.append((thresholds or {})[rule.threshold_ref])
            if isinstance(kind, Date) and not all(type(v) is date for v in values):
                raise SolverError(f"fact {name!r} is a date but a threshold is not")
            if isinstance(kind, Numeric) and not all(_is_number(v) for v in values):
                raise SolverError(f"fact {name!r} is numeric but a threshold is not")
            out[name] = threshold_domain(values, integer=isinstance(kind, Numeric) and kind.integer)
        else:
            raise SolverError(f"unknown fact kind for {name!r}")
    return out


@dataclass(frozen=True, slots=True)
class DeferralResult:
    """``outcome`` is PERMIT, DENY or HOLD.

    ``deciding_rules`` / ``facts_read`` are the unions over every enumerated branch (empty
    for HOLD). ``non_decisive_unknowns`` lists enumerated unknowns that cannot change a
    unique outcome; ``decisive_unknowns`` lists those whose value changes the outcome (HOLD
    from differing outcomes only). ``reason`` is set only for HOLD.
    """

    outcome: str
    deciding_rules: tuple[str, ...] = ()
    facts_read: tuple[str, ...] = ()
    non_decisive_unknowns: tuple[str, ...] = ()
    decisive_unknowns: tuple[str, ...] = ()
    reason: str | None = None


class _Stop(Exception):
    def __init__(self, reason: str, unknown: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.unknown = unknown


class _Enumeration:
    def __init__(self, goals: Sequence[str], rules: Sequence[RuleNode], semantics: OperatorSemantics,
                 ontology: OntologyProvider, thresholds: Mapping[str, object] | None,
                 domains: Mapping[str, Sequence[object]], max_solves: int) -> None:
        self.goals = goals
        self.rules = rules
        self.semantics = semantics
        self.ontology = ontology
        self.thresholds = thresholds
        self.domains = domains
        self.max_solves = max_solves
        self.solves = 0
        self.enumerated: set[str] = set()
        self.decisive: set[str] = set()
        self.deciding: set[str] = set()
        self.read: set[str] = set()

    def run(self, facts: Mapping[str, object]) -> set[str]:
        """Outcomes reachable below ``facts``; raises ``_Stop`` when it cannot enumerate."""
        self.solves += 1
        if self.solves > self.max_solves:
            raise _Stop(REASON_BUDGET, "")
        d = solve(self.goals, self.rules, facts, self.semantics, self.ontology, self.thresholds)
        if d.outcome != UNDETERMINED:
            self.deciding.update(d.deciding_rules)
            self.read.update(d.facts_read)
            return {d.outcome}
        missing = d.missing_facts[0]
        values = self.domains.get(missing)
        if not values:
            raise _Stop(REASON_NO_DOMAIN, missing)
        self.enumerated.add(missing)
        outcomes: set[str] = set()
        for value in values:
            outcomes |= self.run({**facts, missing: value})
        if len(outcomes) > 1:
            self.decisive.add(missing)
        return outcomes


def solve_with_deferral(goals: Sequence[str], rules: Sequence[RuleNode], facts: Mapping[str, object],
                        semantics: OperatorSemantics, ontology: OntologyProvider,
                        domains: Mapping[str, Sequence[object]], max_solves: int,
                        thresholds: Mapping[str, object] | None = None,
                        fact_kinds: Mapping[str, FactKind] | None = None) -> DeferralResult:
    """Solve; if undetermined, enumerate admissible values of the missing facts.

    ``max_solves`` bounds the number of solver runs and must be at least 1. ``fact_kinds``
    declares how further unknowns are enumerated (see module docstring); a fact may appear
    in ``domains`` or ``fact_kinds``, not both.
    """
    if max_solves < 1:
        raise SolverError("max_solves must be at least 1")
    if fact_kinds:
        clash = sorted(set(domains) & set(fact_kinds))
        if clash:
            raise SolverError(f"fact {clash[0]!r} is in both domains and fact_kinds")
        domains = {**domains, **resolve_fact_domains(rules, thresholds, fact_kinds)}
    enum = _Enumeration(goals, rules, semantics, ontology, thresholds, domains, max_solves)
    try:
        outcomes = enum.run(facts)
    except _Stop as stop:
        return DeferralResult(HOLD, reason=stop.reason)
    except RecursionError:
        return DeferralResult(HOLD, reason=REASON_BUDGET)
    if len(outcomes) > 1:
        return DeferralResult(HOLD, reason=REASON_OUTCOME_DIFFERS,
                              decisive_unknowns=tuple(sorted(enum.decisive)),
                              non_decisive_unknowns=tuple(sorted(enum.enumerated - enum.decisive)))
    (outcome,) = outcomes
    return DeferralResult(outcome, deciding_rules=tuple(sorted(enum.deciding)),
                          facts_read=tuple(sorted(enum.read)),
                          non_decisive_unknowns=tuple(sorted(enum.enumerated)))
