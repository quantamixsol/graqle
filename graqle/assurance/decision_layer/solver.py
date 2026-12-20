"""Deterministic solver: decision plus minimal deciding rule set.

The solver evaluates provider-supplied rule nodes over known facts and returns
``(decision, deciding_rule_set)``. Same inputs give the same result, every time:
rules are visited in sorted id order and nothing random or time-dependent is read.

Operator meaning is injected through ``OperatorSemantics``; the SDK holds no domain
operators, thresholds or vocabulary. Facts are read lazily, so only facts in the cone of
the deciding rules are ever touched (``Decision.facts_read``).

Rule semantics (checked in this fixed order):
  1. exceptions: if any named exception rule is true, the rule is waived (satisfied);
  2. required_evidence: every named fact must be present and not ``None``;
  3. operator over the operand facts and the named threshold;
  4. delegation: the named rule must itself be true.

A fact needed but absent yields ``UNDETERMINED`` (fail closed; enumeration over such facts
is handled by the deferral module). Any structural problem raises ``SolverError``; nothing
is guessed.
"""

# -- graqle:intelligence --
# module: graqle.assurance.decision_layer.solver
# risk: LOW (impact radius: 0 modules -- new file, no existing callers)
# dependencies: abc, dataclasses, graqle.assurance.decision_layer.schema
# constraints: never imported when DagSettings.decision_layer is off
# -- /graqle:intelligence --

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Mapping, Sequence

from graqle.assurance.decision_layer.schema import (
    OntologyProvider,
    RuleNode,
    TypedRecord,
    validate_rule,
)

__all__ = [
    "PERMIT",
    "DENY",
    "UNDETERMINED",
    "Decision",
    "OperatorSemantics",
    "SolverError",
    "facts_from_records",
    "solve",
]

PERMIT = "PERMIT"
DENY = "DENY"
UNDETERMINED = "UNDETERMINED"


class SolverError(RuntimeError):
    """Structurally invalid solver input; the solver fails closed."""


class OperatorSemantics(ABC):
    """Caller-supplied meaning of rule operators. No defaults live in the SDK."""

    @abstractmethod
    def evaluate(self, operator: str, values: tuple[object, ...], threshold: object | None) -> bool:
        """Evaluate ``operator`` over operand values and the resolved threshold."""


@dataclass(frozen=True, slots=True)
class Decision:
    outcome: str
    deciding_rules: tuple[str, ...]
    facts_read: tuple[str, ...]
    missing_facts: tuple[str, ...] = ()


class _Undetermined(Exception):
    def __init__(self, missing: str) -> None:
        super().__init__(missing)
        self.missing = missing


def facts_from_records(records: Sequence[TypedRecord]) -> dict[str, object]:
    """Flatten records into ``"<record_id>.<field>"`` fact names."""
    facts: dict[str, object] = {}
    for r in records:
        for name, value in r.fields.items():
            key = f"{r.record_id}.{name}"
            if key in facts:
                raise SolverError(f"duplicate fact {key!r}")
            facts[key] = value
    return facts


class _Run:
    def __init__(self, rules: Mapping[str, RuleNode], facts: Mapping[str, object],
                 semantics: OperatorSemantics, thresholds: Mapping[str, object]) -> None:
        self.rules = rules
        self.facts = facts
        self.semantics = semantics
        self.thresholds = thresholds
        self.read: set[str] = set()
        self.memo: dict[str, tuple[bool, frozenset[str]]] = {}

    def fact(self, name: str) -> object:
        if name not in self.facts:
            raise _Undetermined(name)
        self.read.add(name)
        return self.facts[name]

    def rule(self, rule_id: str, path: tuple[str, ...] = ()) -> tuple[bool, frozenset[str]]:
        if rule_id in self.memo:
            return self.memo[rule_id]
        if rule_id in path:
            raise SolverError(f"rule reference cycle at {rule_id!r}")
        node = self.rules.get(rule_id)
        if node is None:
            raise SolverError(f"unknown rule {rule_id!r}")
        trail = (*path, rule_id)
        support: set[str] = {rule_id}

        waived = False
        for exc in sorted(node.exceptions):
            holds, sub = self.rule(exc, trail)
            support |= sub
            if holds:
                waived = True
                support = {rule_id} | sub  # the true exception alone explains the waiver
                break
        if waived:
            return self._done(rule_id, True, support)

        for name in sorted(node.required_evidence):
            if self.fact(name) is None:
                return self._done(rule_id, False, support)

        threshold = None
        if node.threshold_ref is not None:
            if node.threshold_ref not in self.thresholds:
                raise SolverError(f"unresolved threshold reference {node.threshold_ref!r}")
            threshold = self.thresholds[node.threshold_ref]
        values = tuple(self.fact(name) for name in node.operands)
        result = self.semantics.evaluate(node.operator, values, threshold)
        if not isinstance(result, bool):
            raise SolverError(f"operator {node.operator!r} returned a non-bool")
        if not result:
            return self._done(rule_id, False, support)

        if node.delegation is not None:
            holds, sub = self.rule(node.delegation, trail)
            support |= sub
            if not holds:
                return self._done(rule_id, False, support)
        return self._done(rule_id, True, support)

    def _done(self, rule_id: str, value: bool, support: set[str] | frozenset[str]) -> tuple[bool, frozenset[str]]:
        out = (value, frozenset(support))
        self.memo[rule_id] = out
        return out


def solve(goals: Sequence[str], rules: Sequence[RuleNode], facts: Mapping[str, object],
          semantics: OperatorSemantics, ontology: OntologyProvider,
          thresholds: Mapping[str, object] | None = None) -> Decision:
    """PERMIT iff every goal rule is true; DENY iff some goal rule is false.

    ``deciding_rules`` is the support of the decision: for PERMIT the union of the goal
    supports; for DENY the support of the first false goal (sorted id order) only.
    """
    if not goals:
        raise SolverError("at least one goal rule is required")
    by_id: dict[str, RuleNode] = {}
    for rule in rules:
        if rule.rule_id in by_id:
            raise SolverError(f"duplicate rule_id {rule.rule_id!r}")
        problems = validate_rule(rule, ontology)
        if problems:
            raise SolverError(f"invalid rule {rule.rule_id!r}: {problems[0].code}")
        by_id[rule.rule_id] = rule

    run = _Run(by_id, facts, semantics, thresholds or {})
    permit_support: set[str] = set()
    for goal in sorted(set(goals)):
        try:
            holds, support = run.rule(goal)
        except _Undetermined as u:
            return Decision(UNDETERMINED, (), tuple(sorted(run.read)), (u.missing,))
        if not holds:
            return Decision(DENY, tuple(sorted(support)), tuple(sorted(run.read)))
        permit_support |= support
    return Decision(PERMIT, tuple(sorted(permit_support)), tuple(sorted(run.read)))
