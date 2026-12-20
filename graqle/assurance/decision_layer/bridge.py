"""DAG bridge: the decision layer's outcome mapped onto the five gate verdicts.

The gate (CR-015) runs its own pipeline first; with ``decision_layer == "graph"`` it then
consults the layer and keeps the STRICTER of the two outcomes (non-compensatory):

  * layer ``DENY``   -> REJECT
  * layer ``HOLD``   -> HOLD (propagates over EXECUTE and REPLAN)
  * layer ``PERMIT`` -> no change; EXECUTE still needs every other gate to agree
  * layer missing, raising, or returning anything else -> ESCALATE (fail closed)

A layer ``PERMIT`` can never lift a hard-gate veto, a contradiction, a provenance failure or
any other non-EXECUTE outcome. EXECUTE, REPLAN and ESCALATE are reachable through the base
pipeline, HOLD and REJECT through the layer as well.
"""

# -- graqle:intelligence --
# module: graqle.assurance.decision_layer.bridge
# risk: MEDIUM (consumed by graqle.assurance.gate only when the switch is "graph")
# dependencies: graqle.assurance.{gate,outcomes}, graqle.assurance.decision_layer.{solver,deferral,schema}
# constraints: never imported when DagSettings.decision_layer is off
# -- /graqle:intelligence --

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any

from graqle.assurance.decision_layer.deferral import HOLD, solve_with_deferral
from graqle.assurance.decision_layer.schema import OntologyProvider, RuleNode, TypedRecord
from graqle.assurance.decision_layer.solver import (
    DENY,
    PERMIT,
    OperatorSemantics,
    facts_from_records,
)
from graqle.assurance.gate import DagVerdict, EvaluationContext, GateCandidate
from graqle.assurance.outcomes import GateOutcome

logger = logging.getLogger(__name__)

__all__ = ["NOT_APPLICABLE", "apply_decision_layer", "combine_outcome", "make_layer_stage"]

RULE_LAYER_DENY = "DAG-RT-L01"
RULE_LAYER_HOLD = "DAG-RT-L02"
RULE_LAYER_ERROR = "DAG-RT-L03"

#: Layer outcome meaning "no opinion" (no provider configured). Never stricter than the base.
NOT_APPLICABLE = "NOT_APPLICABLE"

# Strictness order used to keep the stricter of the base and the layer outcome.
_STRICTNESS = {
    GateOutcome.EXECUTE: 0,
    GateOutcome.REPLAN: 1,
    GateOutcome.HOLD: 2,
    GateOutcome.ESCALATE: 3,
    GateOutcome.REJECT: 4,
}


def _stricter(dv: DagVerdict, outcome: GateOutcome, *, rule: str, codes: Sequence[str],
              errors: Sequence[str] = ()) -> DagVerdict:
    if _STRICTNESS[outcome] <= _STRICTNESS[dv.outcome]:
        return dv
    return dv.downgraded(outcome, rule=rule, codes=codes, errors=errors)


def apply_decision_layer(
    dv: DagVerdict,
    stage: Callable[[GateCandidate, EvaluationContext], Any] | None,
    candidate: GateCandidate,
    ctx: EvaluationContext,
) -> DagVerdict:
    """Combine the base verdict with the layer's outcome. Never raises, never lowers strictness."""
    if dv.outcome is GateOutcome.REJECT:
        return dv  # nothing is stricter
    _label, found, lrule, lcodes, lerrors = layer_result(stage, candidate, ctx)
    return _stricter(dv, found, rule=lrule, codes=lcodes, errors=lerrors)


def layer_result(
    stage: Callable[[GateCandidate, EvaluationContext], Any] | None,
    candidate: GateCandidate,
    ctx: EvaluationContext,
) -> tuple[str, GateOutcome, str, tuple[str, ...], tuple[str, ...]]:
    """The one shared layer evaluation used by both gate hosts. Never raises.

    Returns ``(label, outcome, rule, codes, errors)``: ``label`` is the layer verdict as
    recorded (PERMIT, DENY, HOLD, NOT_APPLICABLE or ERROR); ``outcome`` is the gate outcome the
    layer asks for (EXECUTE when it has no objection).
    """
    err = ("DAG-TR-010-EVALUATION_ERROR",)
    if stage is None:
        return ("ERROR", GateOutcome.ESCALATE, RULE_LAYER_ERROR, err,
                ("decision_layer: switch is graph but no layer is wired",))
    try:
        layer_outcome = getattr(stage(candidate, ctx), "outcome", None)
    except Exception as exc:  # fail closed; the layer never decides EXECUTE alone
        logger.warning("decision layer failed closed: %s", type(exc).__name__)
        return ("ERROR", GateOutcome.ESCALATE, RULE_LAYER_ERROR, err,
                (f"decision_layer: {type(exc).__name__}",))
    if layer_outcome == PERMIT or layer_outcome == NOT_APPLICABLE:
        # NOT_APPLICABLE: the layer has no opinion; the base verdict stands
        return (str(layer_outcome), GateOutcome.EXECUTE, "", (), ())
    if layer_outcome == DENY:
        return ("DENY", GateOutcome.REJECT, RULE_LAYER_DENY, ("DAG-TR-017-DECISION_LAYER_DENY",), ())
    if layer_outcome == HOLD:
        return ("HOLD", GateOutcome.HOLD, RULE_LAYER_HOLD, ("DAG-TR-012-HOLD_EVIDENCE_INCOMPLETE",), ())
    return ("ERROR", GateOutcome.ESCALATE, RULE_LAYER_ERROR, err,
            ("decision_layer: unrecognised outcome",))


def combine_outcome(
    outcome: GateOutcome,
    rule: str,
    codes: Sequence[str],
    stage: Callable[[GateCandidate, EvaluationContext], Any] | None,
    candidate: GateCandidate,
    ctx: EvaluationContext,
) -> tuple[GateOutcome, str, list[str], list[str], str]:
    """Same combination as :func:`apply_decision_layer`, on a bare outcome (pre-record).

    Returns ``(outcome, rule, codes, errors, layer_label)``; the base values come back
    untouched unless the layer is strictly stricter. The label is the layer verdict for the
    provenance record (``NOT_EVALUATED`` when the base was already REJECT). Never raises.
    """
    if outcome is GateOutcome.REJECT:
        return outcome, rule, list(codes), [], "NOT_EVALUATED"
    label, found, lrule, lcodes, lerrors = layer_result(stage, candidate, ctx)
    if _STRICTNESS[found] < _STRICTNESS[outcome]:
        return outcome, rule, list(codes), [], label
    if _STRICTNESS[found] == _STRICTNESS[outcome]:
        # Same strictness: keep the base outcome and rule, but never drop the layer error text.
        return outcome, rule, list(codes), list(lerrors), label
    return found, lrule, list(dict.fromkeys([*codes, *lcodes])), list(lerrors), label


def make_layer_stage(
    *,
    goals: Sequence[str],
    rules: Sequence[RuleNode],
    semantics: OperatorSemantics,
    ontology: OntologyProvider,
    domains: dict[str, Sequence[object]],
    max_solves: int,
    records_for: Callable[[GateCandidate, EvaluationContext], Sequence[TypedRecord]],
    thresholds: dict[str, object] | None = None,
) -> Callable[[GateCandidate, EvaluationContext], Any]:
    """Build the ``GateComponents.decision_layer`` callable from solver inputs.

    Every input (goals, rules, domains, budgets, thresholds) is supplied by the caller; the
    SDK holds no defaults.
    """

    def stage(candidate: GateCandidate, ctx: EvaluationContext) -> Any:
        facts = facts_from_records(records_for(candidate, ctx))
        return solve_with_deferral(goals, rules, facts, semantics, ontology, domains,
                                   max_solves, thresholds)

    return stage
