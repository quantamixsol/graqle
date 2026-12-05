"""Ingest the third-party sample files in tests/fixtures/ingest (TG-78).

All files except ``spdx3-ai-package-SYNTHETIC.json`` are unmodified public
samples (see tests/fixtures/ingest/README.md). The SYNTHETIC file was written
from the SPDX AI profile model text because no official AIPackage example
exists; it is not a real-world sample.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from graqle.ingest import IngestError, ingest_file
from graqle.ontology.typed_registry import find_nodes

FIX = Path(__file__).resolve().parent.parent / "fixtures" / "ingest"


def _types(graph, type_name):
    return [n for n in graph["nodes"] if n["type"] == type_name]


@pytest.mark.parametrize(
    "name",
    [
        "cdx-valid-machine-learning-1.6.json",
        "cdx-valid-machine-learning-considerations-env-1.6.json",
    ],
)
def test_cyclonedx_ml_bom(name):
    graph = ingest_file(FIX / name)
    comps = _types(graph, "BomComponent")
    assert comps
    assert any(c.get("component_type") == "machine-learning-model" for c in comps)
    assert all(c["source_file"] == name for c in comps)
    assert all(isinstance(c.get("source_line"), int) for c in comps)


@pytest.mark.parametrize(
    "name,expected",
    [
        ("spdx3-package1.json", ["packageName"]),
        ("spdx3-sbom1.json", []),
        ("spdx3-spdx_document1.json", []),
    ],
)
def test_spdx3_official_examples(name, expected):
    graph = ingest_file(FIX / name)
    assert [n["name"] for n in _types(graph, "BomComponent")] == expected


def test_spdx3_package_version_and_line():
    node = _types(ingest_file(FIX / "spdx3-package1.json"), "BomComponent")[0]
    assert node["version"] == "12.2"
    assert node["source_line"] == 4


def test_spdx3_synthetic_ai_package():
    graph = ingest_file(FIX / "spdx3-ai-package-SYNTHETIC.json")
    comps = {n["name"]: n for n in _types(graph, "BomComponent")}
    assert comps["synthetic-classifier"]["component_type"] == "AIPackage"
    assert comps["synthetic-runtime"]["component_type"] == "Package"
    assert len(graph["links"]) == 1
    assert graph["links"][0]["relationship"] == "DEPENDS_ON"


@pytest.mark.parametrize(
    "name",
    [
        "sarif-Baseline.sarif",
        "sarif-CodeFlows.sarif",
        "sarif-ContextRegion.sarif",
        "sarif-DefaultRuleConfiguration.sarif",
    ],
)
def test_sarif_samples(name):
    graph = ingest_file(FIX / name)
    assert _types(graph, "ScanTool")
    findings = _types(graph, "ScanFinding")
    assert findings
    assert len(graph["links"]) == len(findings)
    assert all(f["rule_id"] for f in findings)


def test_sarif_baseline_rule_ids():
    graph = ingest_file(FIX / "sarif-Baseline.sarif")
    assert {f["rule_id"] for f in _types(graph, "ScanFinding")} == {"TUT1001"}


def test_schema_file_is_not_ingested():
    with pytest.raises(IngestError):
        ingest_file(FIX / "sarif-schema-2.1.0.json")


def test_find_nodes_on_real_output():
    graph = ingest_file(FIX / "sarif-Baseline.sarif")
    assert find_nodes(graph, "ScanFinding")
