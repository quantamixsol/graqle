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

__all__ = ["apply_decision_layer", "make_layer_stage"]

RULE_LAYER_DENY = "DAG-RT-L01"
RULE_LAYER_HOLD = "DAG-RT-L02"
RULE_LAYER_ERROR = "DAG-RT-L03"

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
    err = ("DAG-TR-010-EVALUATION_ERROR",)
    if stage is None:
        return _stricter(dv, GateOutcome.ESCALATE, rule=RULE_LAYER_ERROR, codes=err,
                         errors=("decision_layer: switch is graph but no layer is wired",))
    try:
        result = stage(candidate, ctx)
        outcome = getattr(result, "outcome", None)
    except Exception as exc:  # fail closed; the layer never decides EXECUTE alone
        logger.warning("decision layer failed closed: %s", type(exc).__name__)
        return _stricter(dv, GateOutcome.ESCALATE, rule=RULE_LAYER_ERROR, codes=err,
                         errors=(f"decision_layer: {type(exc).__name__}",))
    if outcome == PERMIT:
        return dv
    if outcome == DENY:
        return _stricter(dv, GateOutcome.REJECT, rule=RULE_LAYER_DENY,
                         codes=("DAG-TR-017-DECISION_LAYER_DENY",))
    if outcome == HOLD:
        return _stricter(dv, GateOutcome.HOLD, rule=RULE_LAYER_HOLD,
                         codes=("DAG-TR-012-HOLD_EVIDENCE_INCOMPLETE",))
    return _stricter(dv, GateOutcome.ESCALATE, rule=RULE_LAYER_ERROR, codes=err,
                     errors=("decision_layer: unrecognised outcome",))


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
