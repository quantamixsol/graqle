"""Ingest tests for CycloneDX 1.6, SPDX 3.0 and SARIF (TG-78, ingest only)."""

from __future__ import annotations

import json

import pytest

from graqle.ingest import (
    IngestError,
    build_registry,
    ingest_cyclonedx,
    ingest_file,
    ingest_sarif,
    ingest_spdx3,
)
from graqle.ontology.typed_registry import find_nodes

CDX = {
    "bomFormat": "CycloneDX",
    "specVersion": "1.6",
    "components": [
        {"type": "machine-learning-model", "bom-ref": "model-a", "name": "sentiment",
         "version": "2.1"},
        {"type": "library", "bom-ref": "lib-b", "name": "tokenizer", "version": "0.9",
         "components": [{"type": "library", "bom-ref": "lib-c", "name": "regexlib"}]},
    ],
    "dependencies": [{"ref": "model-a", "dependsOn": ["lib-b"]}],
}

SPDX = {
    "@context": "https://spdx.org/rdf/3.0.0/spdx-context.jsonld",
    "@graph": [
        {"type": "ai_AIPackage", "spdxId": "urn:spdx:model1", "name": "classifier"},
        {"type": "software_Package", "spdxId": "urn:spdx:lib1", "name": "runtime",
         "software_packageVersion": "1.0"},
        {"type": "Relationship", "relationshipType": "dependsOn",
         "from": "urn:spdx:model1", "to": ["urn:spdx:lib1"]},
    ],
}

SARIF = {
    "version": "2.1.0",
    "runs": [{
        "tool": {"driver": {"name": "scanner-x"}},
        "results": [
            {"ruleId": "R001", "level": "warning", "message": {"text": "bad call"},
             "locations": [{"physicalLocation": {
                 "artifactLocation": {"uri": "src/app.py"},
                 "region": {"startLine": 42}}}]},
            {"ruleId": "R002", "message": {"text": "no location"}},
        ],
    }],
}


def test_cyclonedx_nodes_edges_and_validation():
    g = ingest_cyclonedx(CDX, "bom.json")
    assert len(g["nodes"]) == 3
    assert build_registry().validate_graph(g).violations == []
    assert g["links"][0]["relationship"] == "DEPENDS_ON"
    model = find_nodes(g, "BomComponent", component_type="machine-learning-model")
    assert model[0]["name"] == "sentiment"


def test_spdx3_ai_package_and_dependency():
    g = ingest_spdx3(SPDX, "ai.spdx3.json")
    assert {n["name"] for n in g["nodes"]} == {"classifier", "runtime"}
    assert len(g["links"]) == 1


def test_sarif_location_provenance():
    g = ingest_sarif(SARIF, "scan.sarif")
    findings = find_nodes(g, "ScanFinding", rule_id="R001")
    assert findings[0]["location_file"] == "src/app.py"
    assert findings[0]["location_line"] == 42
    assert len(g["links"]) == 2


def test_file_ingest_records_source_line(tmp_path):
    p = tmp_path / "bom.json"
    p.write_text(json.dumps(CDX, indent=2), encoding="utf-8")
    g = ingest_file(p)
    by_name = {n["name"]: n for n in g["nodes"]}
    assert by_name["tokenizer"]["source_file"] == "bom.json"
    assert isinstance(by_name["tokenizer"]["source_line"], int)
    assert by_name["tokenizer"]["source_line"] > 1


def test_file_ingest_detects_all_three_formats(tmp_path):
    for name, doc in (("a.json", CDX), ("b.json", SPDX), ("c.sarif", SARIF)):
        p = tmp_path / name
        p.write_text(json.dumps(doc), encoding="utf-8")
        assert ingest_file(p)["nodes"]


def test_no_verdict_or_validity_fields_emitted():
    forbidden = {"verdict", "pass", "valid_from", "valid_until", "issued", "rank"}
    for g in (ingest_cyclonedx(CDX, "a"), ingest_spdx3(SPDX, "b"),
              ingest_sarif(SARIF, "c")):
        for n in g["nodes"]:
            assert not forbidden & set(n)


@pytest.mark.parametrize("fn,doc", [
    (ingest_cyclonedx, {"bomFormat": "Other", "specVersion": "1.6"}),
    (ingest_cyclonedx, {"bomFormat": "CycloneDX", "specVersion": "1.6",
                        "components": [{"type": "library"}]}),
    (ingest_cyclonedx, {"bomFormat": "CycloneDX", "specVersion": "1.6",
                        "components": "x"}),
    (ingest_cyclonedx, {"bomFormat": "CycloneDX", "specVersion": "1.6",
                        "components": [{"name": "a", "bom-ref": "a"}],
                        "dependencies": [{"ref": "a", "dependsOn": ["missing"]}]}),
    (ingest_spdx3, {"nothing": 1}),
    (ingest_spdx3, {"@graph": [{"type": "software_Package", "spdxId": "x"}]}),
    (ingest_sarif, {"version": "1.0", "runs": []}),
    (ingest_sarif, {"version": "2.1.0", "runs": [{"tool": {"driver": {}}}]}),
    (ingest_sarif, {"version": "2.1.0", "runs": [{
        "tool": {"driver": {"name": "t"}}, "results": [{"message": {"text": "m"}}]}]}),
    (ingest_sarif, {"version": "2.1.0", "runs": [{
        "tool": {"driver": {"name": "t"}},
        "results": [{"ruleId": "r", "locations": [{"physicalLocation": {
            "region": {"startLine": "7"}}}]}]}]}),
])
def test_malformed_documents_fail_closed(fn, doc):
    with pytest.raises(IngestError):
        fn(doc, "f.json")


def test_unreadable_and_unknown_files_fail_closed(tmp_path):
    with pytest.raises(IngestError):
        ingest_file(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(IngestError):
        ingest_file(bad)
    unk = tmp_path / "unk.json"
    unk.write_text("{}", encoding="utf-8")
    with pytest.raises(IngestError):
        ingest_file(unk)
