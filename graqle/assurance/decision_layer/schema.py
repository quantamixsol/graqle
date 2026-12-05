"""Typed record / rule-node schema and ontology interface.

The SDK ships INTERFACES only. A provider supplies the domain ontology; this module
holds no domain vocabulary, thresholds or prompts (REL-090-REL, confidentiality rules).

Validation is deterministic and fail-closed: a record that asserts an authority which
its own source span does not evidence is rejected, never repaired.
"""

# -- graqle:intelligence --
# module: graqle.assurance.decision_layer.schema
# risk: LOW (impact radius: 0 modules -- new file, no existing callers)
# dependencies: abc, dataclasses, types
# constraints: never imported when DagSettings.decision_layer is off
# -- /graqle:intelligence --

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

__all__ = [
    "AuthorityClaim",
    "OntologyError",
    "OntologyProvider",
    "RuleNode",
    "SchemaError",
    "SourceSpan",
    "TypedRecord",
    "ValidationResult",
    "Violation",
    "validate_records",
    "validate_rule",
]

# Violation codes (closed set).
UNKNOWN_KIND = "UNKNOWN_KIND"
MISSING_FIELD = "MISSING_FIELD"
UNEVIDENCED_AUTHORITY = "UNEVIDENCED_AUTHORITY"
BROKEN_DELEGATION = "BROKEN_DELEGATION"
DELEGATION_CYCLE = "DELEGATION_CYCLE"
DUPLICATE_ID = "DUPLICATE_ID"
UNKNOWN_OPERATOR = "UNKNOWN_OPERATOR"
BAD_RULE = "BAD_RULE"

# Structural cap on delegation chain length, well under the interpreter recursion limit.
_MAX_DELEGATION_DEPTH = 200


class SchemaError(ValueError):
    """A schema object was constructed with structurally invalid content."""


class OntologyError(RuntimeError):
    """The ontology provider returned something unusable; validation fails closed."""


@dataclass(frozen=True, slots=True)
class SourceSpan:
    """Where in the source a record came from. ``text`` is the verbatim span."""

    source_id: str
    start: int
    end: int
    text: str

    def __post_init__(self) -> None:
        if not self.source_id:
            raise SchemaError("SourceSpan.source_id must be non-empty")
        if self.start < 0 or self.end < self.start:
            raise SchemaError("SourceSpan requires 0 <= start <= end")
        if len(self.text) != self.end - self.start:
            raise SchemaError("SourceSpan.text length must equal end - start")


@dataclass(frozen=True, slots=True)
class AuthorityClaim:
    """An asserted authority/permission and the verbatim quotes that evidence it.

    ``delegated_from`` names the record that holds the authority being delegated.
    """

    holder: str
    permission: str
    evidence: tuple[str, ...] = ()
    delegated_from: str | None = None

    def __post_init__(self) -> None:
        if not self.holder or not self.permission:
            raise SchemaError("AuthorityClaim needs holder and permission")


@dataclass(frozen=True, slots=True)
class TypedRecord:
    """One extracted record. Always carries its source span."""

    record_id: str
    kind: str
    fields: Mapping[str, object]
    span: SourceSpan
    authority: AuthorityClaim | None = None

    def __post_init__(self) -> None:
        if not self.record_id or not self.kind:
            raise SchemaError("TypedRecord needs record_id and kind")
        if not isinstance(self.span, SourceSpan):
            raise SchemaError("TypedRecord.span must be a SourceSpan")
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))


@dataclass(frozen=True, slots=True)
class RuleNode:
    """A machine-evaluable rule. Thresholds are referenced by name, never inlined."""

    rule_id: str
    operator: str
    operands: tuple[str, ...]
    threshold_ref: str | None = None
    exceptions: tuple[str, ...] = ()
    required_evidence: tuple[str, ...] = ()
    delegation: str | None = None


class OntologyProvider(ABC):
    """Domain ontology supplied by the caller. No defaults live in the SDK."""

    @abstractmethod
    def record_kinds(self) -> Mapping[str, frozenset[str]]:
        """Map each record kind to the field names it requires."""

    @abstractmethod
    def operators(self) -> frozenset[str]:
        """Operator names a rule node may use."""

    @abstractmethod
    def authority_kinds(self) -> frozenset[str]:
        """Record kinds that assert an authority and so must carry evidence."""


@dataclass(frozen=True, slots=True)
class Violation:
    code: str
    subject_id: str
    message: str


@dataclass(frozen=True, slots=True)
class ValidationResult:
    accepted: tuple[TypedRecord, ...] = ()
    violations: tuple[Violation, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return not self.violations


def _ontology_view(ontology: OntologyProvider) -> tuple[Mapping[str, frozenset[str]], frozenset[str]]:
    try:
        kinds = ontology.record_kinds()
        authority = ontology.authority_kinds()
    except Exception as exc:  # fail closed: an unusable ontology validates nothing
        raise OntologyError(f"ontology provider failed: {exc}") from exc
    if not isinstance(kinds, Mapping) or not isinstance(authority, (frozenset, set)):
        raise OntologyError("ontology provider returned wrong types")
    return kinds, frozenset(authority)


def _evidenced(record: TypedRecord) -> bool:
    claim = record.authority
    if claim is None or not claim.evidence:
        return False
    return all(q and q in record.span.text for q in claim.evidence)


def validate_records(records: list[TypedRecord] | tuple[TypedRecord, ...],
                     ontology: OntologyProvider) -> ValidationResult:
    """Validate records against the ontology; return accepted records and violations."""
    kinds, authority_kinds = _ontology_view(ontology)
    violations: list[Violation] = []
    by_id: dict[str, TypedRecord] = {}
    for r in records:
        if r.record_id in by_id:
            violations.append(Violation(DUPLICATE_ID, r.record_id, "duplicate record_id"))
        else:
            by_id[r.record_id] = r

    rejected: dict[str, Violation] = {}
    for rid, r in by_id.items():
        if r.kind not in kinds:
            rejected[rid] = Violation(UNKNOWN_KIND, rid, f"kind {r.kind!r} not in ontology")
            continue
        missing = sorted(set(kinds[r.kind]) - set(r.fields))
        if missing:
            rejected[rid] = Violation(MISSING_FIELD, rid, f"missing fields: {', '.join(missing)}")
            continue
        if r.authority is not None or r.kind in authority_kinds:
            if not _evidenced(r):
                rejected[rid] = Violation(
                    UNEVIDENCED_AUTHORITY, rid,
                    "authority not evidenced verbatim in the record's source span")

    # Delegation: each delegated claim must chain to an accepted record, acyclically.
    state: dict[str, bool] = {}

    def chain_ok(rid: str, visiting: tuple[str, ...]) -> bool:
        if rid in state:
            return state[rid]
        if rid in rejected:
            return False
        if len(visiting) >= _MAX_DELEGATION_DEPTH:
            # Fail closed: an over-long chain is rejected, never a RecursionError.
            rejected[rid] = Violation(BROKEN_DELEGATION, rid, "delegation chain too deep")
            state[rid] = False
            return False
        r = by_id[rid]
        parent = r.authority.delegated_from if r.authority else None
        if parent is None:
            state[rid] = True
            return True
        if parent not in by_id:
            rejected[rid] = Violation(BROKEN_DELEGATION, rid, f"delegator {parent!r} not found")
            state[rid] = False
            return False
        if parent == rid or parent in visiting:
            for member in (*visiting, rid):
                rejected.setdefault(member, Violation(DELEGATION_CYCLE, member, "delegation cycle"))
                state[member] = False
            return False
        ok = chain_ok(parent, (*visiting, rid))
        if not ok and rid not in rejected:
            rejected[rid] = Violation(BROKEN_DELEGATION, rid, f"delegator {parent!r} was rejected")
        state[rid] = ok and rid not in rejected
        return state[rid]

    for rid in by_id:
        chain_ok(rid, ())

    accepted = tuple(r for rid, r in by_id.items() if rid not in rejected)
    violations.extend(rejected[rid] for rid in by_id if rid in rejected)
    return ValidationResult(accepted=accepted, violations=tuple(violations))


def validate_rule(rule: RuleNode, ontology: OntologyProvider) -> tuple[Violation, ...]:
    """Check a rule node against the ontology's operator set (fail closed)."""
    try:
        operators = ontology.operators()
    except Exception as exc:
        raise OntologyError(f"ontology provider failed: {exc}") from exc
    out: list[Violation] = []
    if not rule.rule_id:
        out.append(Violation(BAD_RULE, "", "rule_id must be non-empty"))
    if rule.operator not in operators:
        out.append(Violation(UNKNOWN_OPERATOR, rule.rule_id, f"operator {rule.operator!r} not in ontology"))
    if not rule.operands:
        out.append(Violation(BAD_RULE, rule.rule_id, "rule needs at least one operand"))
    if rule.threshold_ref is not None and not isinstance(rule.threshold_ref, str):
        out.append(Violation(BAD_RULE, rule.rule_id, "threshold_ref must be a name, not a literal"))
    return tuple(out)
