"""AI-BOM and code-scan ingest (TG-78, ingest only).

Reads CycloneDX 1.6 (ML-BOM), SPDX 3.0 (JSON-LD, AI profile) and SARIF 2.1
documents and returns generic typed nodes and links (``nodes`` / ``links``,
the shape used by ``graqle.ontology.typed_registry``) with file and line
provenance. Every result is validated against a ``TypedRegistry``; anything
that does not validate raises ``IngestError`` (fail closed).

This module only records what the documents say. It does not interpret
findings, rank sources, assign verdicts or map to any regulatory type.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from graqle.ontology.schema import PropertyConstraint
from graqle.ontology.typed_registry import TypedRegistry

BOM_COMPONENT = "BomComponent"
SCAN_TOOL = "ScanTool"
SCAN_FINDING = "ScanFinding"
DEPENDS_ON = "DEPENDS_ON"
REPORTED_BY = "REPORTED_BY"


class IngestError(ValueError):
    """Raised when a document is malformed or does not validate."""


def build_registry() -> TypedRegistry:
    """Return a registry holding the ingest node and edge types."""
    reg = TypedRegistry()
    prov = [
        PropertyConstraint(name="source_file", required=True, prop_type="str"),
        PropertyConstraint(name="source_line", required=False, prop_type="int"),
    ]
    reg.register_node_type(
        BOM_COMPONENT,
        [
            PropertyConstraint(name="name", required=True, prop_type="str"),
            PropertyConstraint(name="bom_format", required=True, prop_type="str"),
            PropertyConstraint(name="component_type", required=False, prop_type="str"),
            PropertyConstraint(name="version", required=False, prop_type="str"),
            *prov,
        ],
        description="A component listed in a bill of materials",
    )
    reg.register_node_type(
        SCAN_TOOL,
        [PropertyConstraint(name="name", required=True, prop_type="str"), *prov],
        description="A tool that produced a scan run",
    )
    reg.register_node_type(
        SCAN_FINDING,
        [
            PropertyConstraint(name="rule_id", required=True, prop_type="str"),
            PropertyConstraint(name="message", required=False, prop_type="str"),
            PropertyConstraint(name="reported_level", required=False, prop_type="str"),
            PropertyConstraint(name="location_file", required=False, prop_type="str"),
            PropertyConstraint(name="location_line", required=False, prop_type="int"),
            *prov,
        ],
        description=(
            "A result reported in a scan document, recorded as written; "
            "reported_level is the tool's own label, not a verdict"
        ),
    )
    reg.register_edge_type(
        DEPENDS_ON, [BOM_COMPONENT], [BOM_COMPONENT],
        description="Dependency relation declared in a BOM",
    )
    reg.register_edge_type(
        REPORTED_BY, [SCAN_FINDING], [SCAN_TOOL],
        description="Finding was reported by the tool",
    )
    return reg


def _line_of(text: str | None, needle: str | None) -> int | None:
    """1-based line of the first quoted occurrence of ``needle``, else None.

    Caveat: this is a text search, so if the same value appears earlier in the
    file (for example a rule id in a rule table before the result) the line
    points at that earlier occurrence, not necessarily the element itself.
    """
    if not text or not needle:
        return None
    idx = text.find(json.dumps(needle))
    if idx < 0:
        return None
    return text.count("\n", 0, idx) + 1


def _finish(
    nodes: list[dict[str, Any]], links: list[dict[str, Any]]
) -> dict[str, Any]:
    graph = {"nodes": nodes, "links": links}
    report = build_registry().validate_graph(graph)
    errors = [v for v in report.violations if v.severity == "ERROR"]
    if errors:
        raise IngestError(
            "ingested graph failed validation: "
            + "; ".join(v.message for v in errors[:5])
        )
    return graph


def _require_dict(doc: Any, what: str) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise IngestError(f"{what} document must be a JSON object")
    return doc


def _require_list(value: Any, what: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise IngestError(f"{what} must be a list")
    return value


def ingest_cyclonedx(
    doc: Any, source_file: str, text: str | None = None
) -> dict[str, Any]:
    """CycloneDX 1.6 JSON (including ML-BOM machine-learning-model components)."""
    doc = _require_dict(doc, "CycloneDX")
    if doc.get("bomFormat") != "CycloneDX":
        raise IngestError("not a CycloneDX document (bomFormat)")
    if not str(doc.get("specVersion", "")).startswith("1."):
        raise IngestError("unsupported CycloneDX specVersion")
    nodes: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    ref_to_id: dict[str, str] = {}
    seen_ids: set[str] = set()

    def walk(components: list[Any]) -> None:
        for comp in components:
            if not isinstance(comp, dict) or not comp.get("name"):
                raise IngestError("CycloneDX component without a name")
            ref = comp.get("bom-ref") or f"{comp['name']}@{comp.get('version', '')}"
            nid = f"bom:{source_file}:{ref}"
            node: dict[str, Any] = {
                "id": nid, "type": BOM_COMPONENT, "name": str(comp["name"]),
                "bom_format": "CycloneDX", "source_file": source_file,
            }
            if comp.get("type"):
                node["component_type"] = str(comp["type"])
            if comp.get("version"):
                node["version"] = str(comp["version"])
            line = _line_of(text, comp.get("bom-ref") or comp["name"])
            if line is not None:
                node["source_line"] = line
            if nid in seen_ids:
                raise IngestError(f"duplicate component reference '{ref}'")
            seen_ids.add(nid)
            nodes.append(node)
            if comp.get("bom-ref"):
                ref_to_id[comp["bom-ref"]] = nid
            walk(_require_list(comp.get("components"), "components"))

    walk(_require_list(doc.get("components"), "components"))
    for dep in _require_list(doc.get("dependencies"), "dependencies"):
        if not isinstance(dep, dict):
            raise IngestError("dependency entry must be an object")
        src = ref_to_id.get(dep.get("ref"))
        for tgt_ref in _require_list(dep.get("dependsOn"), "dependsOn"):
            tgt = ref_to_id.get(tgt_ref)
            if src is None or tgt is None:
                raise IngestError(f"dependency references unknown component '{tgt_ref}'")
            links.append({"source": src, "target": tgt, "relationship": DEPENDS_ON})
    return _finish(nodes, links)


_SPDX_PACKAGES = ("Package", "AIPackage", "software_Package", "ai_AIPackage")
_SPDX_DEP_TYPES = ("dependsOn", "hasDependency")


def ingest_spdx3(
    doc: Any, source_file: str, text: str | None = None
) -> dict[str, Any]:
    """SPDX 3.0 JSON-LD: software/AI packages from ``@graph`` elements."""
    doc = _require_dict(doc, "SPDX 3.0")
    elements = doc.get("@graph")
    if elements is None and "type" in doc:
        # Official examples are single-element JSON-LD documents; the
        # ``element`` list on SpdxDocument/Sbom holds references, not elements.
        elements = [doc]
    if elements is None:
        raise IngestError("SPDX 3.0 document has no @graph")
    nodes: list[dict[str, Any]] = []
    spdx_ids: dict[str, str] = {}
    pending: list[tuple[str, str]] = []
    for el in _require_list(elements, "@graph"):
        if not isinstance(el, dict):
            raise IngestError("SPDX element must be an object")
        etype = str(el.get("type", el.get("@type", "")))
        short = etype.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
        if short == "Relationship":
            if el.get("relationshipType") in _SPDX_DEP_TYPES:
                for to in _require_list(el.get("to"), "to"):
                    pending.append((str(el.get("from")), str(to)))
            continue
        if short not in _SPDX_PACKAGES:
            continue
        sid = el.get("spdxId") or el.get("@id")
        name = el.get("name")
        if not sid or not name:
            raise IngestError("SPDX package needs spdxId and name")
        nid = f"bom:{source_file}:{sid}"
        if str(sid) in spdx_ids:
            raise IngestError(f"duplicate SPDX element '{sid}'")
        node: dict[str, Any] = {
            "id": nid, "type": BOM_COMPONENT, "name": str(name),
            "bom_format": "SPDX-3.0", "component_type": short.rsplit("_", 1)[-1],
            "source_file": source_file,
        }
        version = el.get("software_packageVersion") or el.get("packageVersion")
        if version:
            node["version"] = str(version)
        line = _line_of(text, sid)
        if line is not None:
            node["source_line"] = line
        nodes.append(node)
        spdx_ids[str(sid)] = nid
    links = []
    for frm, to in pending:
        if frm not in spdx_ids or to not in spdx_ids:
            raise IngestError(f"relationship references unknown element '{to}'")
        links.append(
            {"source": spdx_ids[frm], "target": spdx_ids[to], "relationship": DEPENDS_ON}
        )
    return _finish(nodes, links)


def ingest_sarif(
    doc: Any, source_file: str, text: str | None = None
) -> dict[str, Any]:
    """SARIF 2.1 results; location file/line are taken from the first location."""
    doc = _require_dict(doc, "SARIF")
    if not str(doc.get("version", "")).startswith("2."):
        raise IngestError("unsupported SARIF version")
    nodes: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    for r_idx, run in enumerate(_require_list(doc.get("runs"), "runs")):
        if not isinstance(run, dict):
            raise IngestError("SARIF run must be an object")
        driver = (run.get("tool") or {}).get("driver") or {}
        if not driver.get("name"):
            raise IngestError("SARIF run has no tool.driver.name")
        tool_id = f"scan:{source_file}:run{r_idx}"
        nodes.append({
            "id": tool_id, "type": SCAN_TOOL, "name": str(driver["name"]),
            "source_file": source_file,
        })
        for res_idx, res in enumerate(_require_list(run.get("results"), "results")):
            if not isinstance(res, dict):
                raise IngestError("SARIF result must be an object")
            rule_id = res.get("ruleId")
            if not rule_id:
                raise IngestError("SARIF result has no ruleId")
            fid = f"scan:{source_file}:run{r_idx}:result{res_idx}"
            node: dict[str, Any] = {
                "id": fid, "type": SCAN_FINDING, "rule_id": str(rule_id),
                "source_file": source_file,
            }
            msg = (res.get("message") or {}).get("text")
            if msg:
                node["message"] = str(msg)
            if res.get("level"):
                node["reported_level"] = str(res["level"])
            locs = _require_list(res.get("locations"), "locations")
            if locs and isinstance(locs[0], dict):
                phys = locs[0].get("physicalLocation") or {}
                uri = (phys.get("artifactLocation") or {}).get("uri")
                start = (phys.get("region") or {}).get("startLine")
                if uri:
                    node["location_file"] = str(uri)
                if isinstance(start, int) and not isinstance(start, bool):
                    node["location_line"] = start
                elif start is not None:
                    raise IngestError("SARIF region.startLine must be an integer")
            line = _line_of(text, rule_id)
            if line is not None:
                node["source_line"] = line
            nodes.append(node)
            links.append({"source": fid, "target": tool_id, "relationship": REPORTED_BY})
    return _finish(nodes, links)


def ingest_file(path: str | Path) -> dict[str, Any]:
    """Load a JSON file and ingest it, detecting the format. Fails closed."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
        doc = json.loads(text)
    except (OSError, ValueError) as exc:
        raise IngestError(f"cannot read {p}: {exc}") from exc
    if not isinstance(doc, dict):
        raise IngestError("document must be a JSON object")
    name = p.name
    if doc.get("bomFormat") == "CycloneDX":
        return ingest_cyclonedx(doc, name, text)
    if "runs" in doc and "version" in doc:
        return ingest_sarif(doc, name, text)
    if "@graph" in doc or "@context" in doc:
        return ingest_spdx3(doc, name, text)
    raise IngestError("unrecognised document format")
