"""Extractor interface and provider plumbing for the decision layer.

The SDK ships interfaces only. A provider supplies the :class:`Extractor`
(whatever turns source text into records) and the :class:`ExtractionOntology`
(which record types and fields are legal). This module holds no prompts,
vocabularies, thresholds or domain defaults.

Contract:

* no extractor or no ontology configured -> :class:`ConfigurationError`
  (names only in the message, never values);
* every returned record is validated against the ontology and must carry a
  :class:`SourceSpan` that lies inside the source text; a record that fails is
  rejected with :class:`ExtractionValidationError`. Nothing is repaired or
  guessed, and the first failure rejects the whole batch (fail closed).

Not imported by ``graqle.assurance.__init__``.
"""

from __future__ import annotations

# -- graqle:intelligence --
# module: graqle.assurance.decision_extractor
# risk: LOW (impact radius: 0 modules -- new file, no existing callers)
# dependencies: graqle.config.exceptions
# constraints: interfaces only; no prompts, vocabularies, thresholds or domain defaults
# -- /graqle:intelligence --

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from graqle.config.exceptions import ConfigurationError, GraqleConfigError

__all__ = [
    "ConfigurationError",
    "ExtractionOntology",
    "ExtractionValidationError",
    "Extractor",
    "SourceSpan",
    "TypedRecord",
    "extract_records",
    "validate_record",
]


class ExtractionValidationError(GraqleConfigError):
    """A record failed schema or source-span validation. Messages name the
    record index and the rule, never the record content."""


@dataclass(frozen=True)
class SourceSpan:
    """Half-open character range ``[start, end)`` in the source ``source_id``."""

    source_id: str
    start: int
    end: int

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, str) or not self.source_id:
            raise ExtractionValidationError("span.source_id must be a non-empty string")
        for name in ("start", "end"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ExtractionValidationError(f"span.{name} must be an int")
        if self.start < 0 or self.end <= self.start:
            raise ExtractionValidationError("span must satisfy 0 <= start < end")


@dataclass(frozen=True)
class TypedRecord:
    """One extracted record: a type, its fields and where it came from."""

    record_type: str
    fields: Mapping[str, Any] = field(default_factory=dict)
    span: SourceSpan | None = None


@runtime_checkable
class ExtractionOntology(Protocol):
    """Provider-supplied schema: record type -> required field names."""

    def record_types(self) -> Mapping[str, frozenset[str]]: ...


@runtime_checkable
class Extractor(Protocol):
    """Provider-supplied extractor. Reads text, never decides."""

    def extract(
        self, text: str, source_id: str, ontology: ExtractionOntology
    ) -> Sequence[TypedRecord]: ...


def validate_record(
    record: object,
    ontology: ExtractionOntology,
    *,
    text: str,
    source_id: str,
    index: int = 0,
) -> TypedRecord:
    """Return ``record`` if it conforms; raise ``ExtractionValidationError``."""
    if not isinstance(record, TypedRecord):
        raise ExtractionValidationError(f"record[{index}]: not a TypedRecord")
    schema = ontology.record_types()
    if record.record_type not in schema:
        raise ExtractionValidationError(f"record[{index}]: record_type not in ontology")
    if not isinstance(record.fields, Mapping):
        raise ExtractionValidationError(f"record[{index}]: fields is not a mapping")
    missing = schema[record.record_type] - set(record.fields)
    if missing:
        raise ExtractionValidationError(
            f"record[{index}]: missing required fields ({len(missing)})"
        )
    span = record.span
    if not isinstance(span, SourceSpan):
        raise ExtractionValidationError(f"record[{index}]: source span missing")
    if span.source_id != source_id:
        raise ExtractionValidationError(f"record[{index}]: span.source_id mismatch")
    if span.end > len(text):
        raise ExtractionValidationError(f"record[{index}]: span outside source text")
    return record


def extract_records(
    text: str,
    source_id: str,
    *,
    extractor: Extractor | None,
    ontology: ExtractionOntology | None,
) -> tuple[TypedRecord, ...]:
    """Run the provider's extractor and return only validated records.

    Raises :class:`ConfigurationError` when the extractor or ontology is
    absent or does not implement its interface; raises
    :class:`ExtractionValidationError` on the first non-conforming record.
    A provider exception propagates unchanged (never swallowed).
    """
    if ontology is None or not isinstance(ontology, ExtractionOntology):
        raise ConfigurationError("decision_layer: ontology provider is not configured")
    if extractor is None or not isinstance(extractor, Extractor):
        raise ConfigurationError("decision_layer: extractor provider is not configured")
    raw = extractor.extract(text, source_id, ontology)
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        raise ExtractionValidationError("extractor must return a sequence of records")
    return tuple(
        validate_record(r, ontology, text=text, source_id=source_id, index=i)
        for i, r in enumerate(raw)
    )
