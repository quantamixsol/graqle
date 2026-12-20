"""Acceptance: no provider -> ConfigurationError; output validates
against the schema; every record carries a source span. Synthetic fixtures only."""

from __future__ import annotations

import pytest

from graqle.assurance.decision_extractor import (
    ConfigurationError,
    ExtractionValidationError,
    SourceSpan,
    TypedRecord,
    extract_records,
)

TEXT = "alpha beta gamma"


class _Onto:
    def record_types(self):
        return {"thing": frozenset({"name"})}


class _Ex:
    def __init__(self, records):
        self._records = records

    def extract(self, text, source_id, ontology):
        return self._records


def _rec(**kw):
    base = dict(record_type="thing", fields={"name": "a"}, span=SourceSpan("s1", 0, 5))
    base.update(kw)
    return TypedRecord(**base)


def test_no_extractor_raises_configuration_error():
    with pytest.raises(ConfigurationError):
        extract_records(TEXT, "s1", extractor=None, ontology=_Onto())


def test_no_ontology_raises_configuration_error():
    with pytest.raises(ConfigurationError):
        extract_records(TEXT, "s1", extractor=_Ex([]), ontology=None)


def test_object_without_interface_raises_configuration_error():
    with pytest.raises(ConfigurationError):
        extract_records(TEXT, "s1", extractor=object(), ontology=_Onto())


def test_valid_records_returned_with_spans():
    out = extract_records(TEXT, "s1", extractor=_Ex([_rec(), _rec(span=SourceSpan("s1", 6, 10))]), ontology=_Onto())
    assert len(out) == 2
    assert all(isinstance(r.span, SourceSpan) for r in out)


def test_empty_extraction_is_valid():
    assert extract_records(TEXT, "s1", extractor=_Ex([]), ontology=_Onto()) == ()


@pytest.mark.parametrize(
    "bad",
    [
        _rec(span=None),
        _rec(record_type="unknown"),
        _rec(fields={}),
        _rec(span=SourceSpan("other", 0, 5)),
        _rec(span=SourceSpan("s1", 0, 999)),
        "not-a-record",
    ],
)
def test_invalid_record_rejects_batch(bad):
    with pytest.raises(ExtractionValidationError):
        extract_records(TEXT, "s1", extractor=_Ex([_rec(), bad]), ontology=_Onto())


def test_non_sequence_output_rejected():
    with pytest.raises(ExtractionValidationError):
        extract_records(TEXT, "s1", extractor=_Ex("abc"), ontology=_Onto())


def test_provider_exception_propagates():
    class Boom:
        def extract(self, text, source_id, ontology):
            raise RuntimeError("provider down")

    with pytest.raises(RuntimeError):
        extract_records(TEXT, "s1", extractor=Boom(), ontology=_Onto())


@pytest.mark.parametrize("args", [("s", 5, 5), ("s", -1, 2), ("", 0, 1), ("s", True, 3)])
def test_span_rejects_bad_ranges(args):
    with pytest.raises(ExtractionValidationError):
        SourceSpan(*args)


def test_error_messages_do_not_leak_content():
    sensitive = "SENSITIVE-SAMPLE-VALUE"
    with pytest.raises(ExtractionValidationError) as ei:
        extract_records(TEXT, "s1", extractor=_Ex([_rec(record_type=sensitive)]), ontology=_Onto())
    assert sensitive not in str(ei.value)
