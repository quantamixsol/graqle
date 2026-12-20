"""Explanation generated from the deciding set only.

The explanation of a decision is built from the rules in ``DeferralResult.deciding_rules``
and from nothing else: rules outside the deciding set are never rendered, never passed to
the caller's renderer and never named. Wording is caller-supplied (``render_rule``); the SDK
holds no phrasing, vocabulary or thresholds.

For ``HOLD`` there is no deciding set, so the explanation lists the decisive unknowns only
(or the failure ``reason``).

Fail closed: a deciding rule id that is not among the supplied rules raises
``ExplanationError``; an explanation is never produced from a partial deciding set.
"""

# -- graqle:intelligence --
# module: graqle.assurance.decision_layer.explanation
# risk: LOW (impact radius: 0 modules -- new file, no existing callers)
# dependencies: dataclasses, graqle.assurance.decision_layer.deferral, graqle.assurance.decision_layer.schema
# constraints: never imported when DagSettings.decision_layer is off
# -- /graqle:intelligence --

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

from graqle.assurance.decision_layer.deferral import HOLD, DeferralResult
from graqle.assurance.decision_layer.schema import RuleNode

__all__ = ["Explanation", "ExplanationError", "explain"]


class ExplanationError(RuntimeError):
    """The deciding set cannot be explained from the supplied rules."""


@dataclass(frozen=True, slots=True)
class Explanation:
    """``rule_ids`` is exactly the deciding set; ``lines`` are the rendered rules in id order."""

    outcome: str
    rule_ids: tuple[str, ...]
    lines: tuple[str, ...]
    unknowns: tuple[str, ...] = ()
    reason: str | None = None


def explain(result: DeferralResult, rules: Sequence[RuleNode],
            render_rule: Callable[[RuleNode], str]) -> Explanation:
    """Explain ``result`` using only the rules in its deciding set."""
    if result.outcome == HOLD:
        return Explanation(HOLD, (), (), unknowns=result.decisive_unknowns, reason=result.reason)
    by_id: dict[str, RuleNode] = {}
    for rule in rules:
        if rule.rule_id in by_id:
            raise ExplanationError(f"duplicate rule id {rule.rule_id!r}")
        by_id[rule.rule_id] = rule
    ids = tuple(sorted(result.deciding_rules))
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise ExplanationError(f"deciding rules not supplied: {missing}")
    return Explanation(result.outcome, ids, tuple(render_rule(by_id[i]) for i in ids))
