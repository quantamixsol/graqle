"""Relevance-checked verification of cited claims.

Interfaces only: the caller injects the :class:`NormaliserVocabulary` (how raw claim
text maps to atomic claim kinds) and the :class:`ApplicabilityEvaluator` (whether a
rule's condition holds for the case records). This module holds no vocabulary,
thresholds or prompts.

Contract (fail closed throughout):

* a claim counts only if at least one rule that makes its requirement applicable
  evaluates true for the case;
* if every such rule evaluates false, the non-applicability is verified and decisive:
  the claim is REJECTED;
* no such rule, an undetermined evaluation, or an evaluator/vocabulary failure ->
  the claim is BLOCKED, never counted;
* normalisation is idempotent: a vocabulary whose output does not normalise to itself
  is refused.
"""

# -- graqle:intelligence --
# module: graqle.assurance.decision_layer.verification
# risk: LOW (impact radius: 0 modules -- new file, no existing callers)
# dependencies: abc, dataclasses, graqle.assurance.decision_layer.schema
# constraints: never imported when DagSettings.decision_layer is off
# -- /graqle:intelligence --

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Sequence

from graqle.assurance.decision_layer.schema import RuleNode, TypedRecord

__all__ = [
    "ApplicabilityEvaluator",
    "Claim",
    "ClaimStatus",
    "ClaimVerdict",
    "NormaliserVocabulary",
    "VerificationError",
    "normalise_claim",
    "verify_claims",
]


class VerificationError(RuntimeError):
    """The vocabulary or evaluator misbehaved; verification fails closed."""


class ClaimStatus:
    """Closed set of claim outcomes."""

    COUNTED = "COUNTED"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"


# Reason codes (closed set).
APPLICABLE_RULE = "APPLICABLE_RULE"
NON_APPLICABLE = "NON_APPLICABLE"
NO_RULE = "NO_RULE"
UNDETERMINED = "UNDETERMINED"
UNKNOWN_CLAIM = "UNKNOWN_CLAIM"
EVALUATOR_ERROR = "EVALUATOR_ERROR"


class NormaliserVocabulary(ABC):
    """Caller-supplied mapping from raw claim text to an atomic claim kind."""

    @abstractmethod
    def normalise(self, raw: str) -> str | None:
        """Return the atomic kind for ``raw`` or None if unrecognised."""


class ApplicabilityEvaluator(ABC):
    """Caller-supplied evaluation of a rule's condition over the case records."""

    @abstractmethod
    def applies(self, rule: RuleNode, records: Sequence[TypedRecord]) -> bool | None:
        """True/False if determined; None if the records leave it undetermined."""


@dataclass(frozen=True, slots=True)
class Claim:
    claim_id: str
    text: str


@dataclass(frozen=True, slots=True)
class ClaimVerdict:
    claim_id: str
    kind: str | None
    status: str
    reason: str
    rule_ids: tuple[str, ...] = ()

    @property
    def decisive_rejection(self) -> bool:
        return self.status == ClaimStatus.REJECTED


def normalise_claim(raw: str, vocabulary: NormaliserVocabulary) -> str | None:
    """Normalise ``raw``; returns None if unrecognised. Raises if not idempotent."""
    try:
        kind = vocabulary.normalise(raw)
        if kind is None:
            return None
        again = vocabulary.normalise(kind)
    except Exception as exc:
        raise VerificationError(f"vocabulary failed: {type(exc).__name__}") from exc
    if not isinstance(kind, str) or not kind or again != kind:
        raise VerificationError("vocabulary normalisation is not idempotent")
    return kind


def verify_claims(
    claims: Sequence[Claim],
    rules: Sequence[RuleNode],
    records: Sequence[TypedRecord],
    vocabulary: NormaliserVocabulary,
    evaluator: ApplicabilityEvaluator,
) -> tuple[ClaimVerdict, ...]:
    """Verify each claim; one verdict per claim, in input order."""
    verdicts: list[ClaimVerdict] = []
    for claim in claims:
        try:
            kind = normalise_claim(claim.text, vocabulary)
        except VerificationError:
            verdicts.append(ClaimVerdict(claim.claim_id, None, ClaimStatus.BLOCKED, UNKNOWN_CLAIM))
            continue
        if kind is None:
            verdicts.append(ClaimVerdict(claim.claim_id, None, ClaimStatus.BLOCKED, UNKNOWN_CLAIM))
            continue
        relevant = tuple(r for r in rules if kind in r.required_evidence)
        if not relevant:
            verdicts.append(ClaimVerdict(claim.claim_id, kind, ClaimStatus.BLOCKED, NO_RULE))
            continue
        results: list[tuple[RuleNode, bool | None]] = []
        failed = False
        for rule in relevant:
            try:
                results.append((rule, evaluator.applies(rule, records)))
            except Exception:
                failed = True
                break
        if failed:
            verdicts.append(ClaimVerdict(claim.claim_id, kind, ClaimStatus.BLOCKED, EVALUATOR_ERROR))
            continue
        true_ids = tuple(r.rule_id for r, v in results if v is True)
        if true_ids:
            verdicts.append(ClaimVerdict(claim.claim_id, kind, ClaimStatus.COUNTED,
                                         APPLICABLE_RULE, true_ids))
        elif all(v is False for _, v in results):
            verdicts.append(ClaimVerdict(claim.claim_id, kind, ClaimStatus.REJECTED,
                                         NON_APPLICABLE, tuple(r.rule_id for r, _ in results)))
        else:
            verdicts.append(ClaimVerdict(claim.claim_id, kind, ClaimStatus.BLOCKED, UNDETERMINED))
    return tuple(verdicts)
