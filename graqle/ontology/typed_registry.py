"""Typed registry: generic typed node and edge registration, validation, queries.

An instance-scoped registry for arbitrary node and edge types. It reuses the
shape classes of ``graqle.ontology.schema`` (PropertyConstraint, NodeShape,
EdgeShape, Violation, ValidationReport) but never touches the module-level
shape tables, and it ships no default types: callers register their own.

Validation is strict (fail closed): an unregistered node or edge type, a
missing required property, a wrong property type or an edge that violates its
source/target types is an ERROR. Query helpers are read-only: they never
mutate the graph they are given and return copies.
"""

# ── graqle:intelligence ──
# module: graqle.ontology.typed_registry
# risk: LOW (impact radius: 0 modules)
# dependencies: __future__, copy, re, typing, schema
# constraints: none
# ── /graqle:intelligence ──

from __future__ import annotations

import copy
import re
from typing import Any

from graqle.ontology.schema import (
    EdgeShape,
    NodeShape,
    PropertyConstraint,
    ValidationReport,
    Violation,
    _validate_property,
)

_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_PROP_TYPES = ("str", "int", "float", "bool", "list", "dict")


class RegistrationError(ValueError):
    """Raised when a type registration is invalid."""


def _check_name(kind: str, name: Any) -> str:
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise RegistrationError(
            f"Invalid {kind} name {name!r}: must match {_NAME_RE.pattern}"
        )
    return name


class TypedRegistry:
    """Registry of node and edge types for one graph schema."""

    def __init__(self) -> None:
        self._nodes: dict[str, NodeShape] = {}
        self._edges: dict[str, EdgeShape] = {}

    # ── registration ────────────────────────────────────────────────────

    def register_node_type(
        self,
        name: str,
        properties: list[PropertyConstraint] | None = None,
        description: str = "",
        allow_extra_properties: bool = True,
    ) -> NodeShape:
        """Register a node type. Re-registering an existing name is an error."""
        _check_name("node type", name)
        if name in self._nodes:
            raise RegistrationError(f"Node type '{name}' is already registered")
        props = list(properties or [])
        seen: set[str] = set()
        for p in props:
            if not isinstance(p, PropertyConstraint):
                raise RegistrationError("properties must be PropertyConstraint")
            if p.prop_type not in _PROP_TYPES:
                raise RegistrationError(
                    f"Property '{p.name}': unknown prop_type '{p.prop_type}'"
                )
            if p.name in seen:
                raise RegistrationError(f"Duplicate property '{p.name}' on '{name}'")
            seen.add(p.name)
            if p.pattern is not None:
                try:
                    re.compile(p.pattern)
                except re.error as exc:
                    raise RegistrationError(
                        f"Property '{p.name}': invalid pattern: {exc}"
                    ) from exc
        shape = NodeShape(
            node_type=name,
            description=description,
            properties=props,
            allow_extra_properties=allow_extra_properties,
        )
        self._nodes[name] = shape
        return shape

    def register_edge_type(
        self,
        name: str,
        source_types: list[str],
        target_types: list[str],
        description: str = "",
    ) -> EdgeShape:
        """Register an edge type between already registered node types."""
        _check_name("edge type", name)
        if name in self._edges:
            raise RegistrationError(f"Edge type '{name}' is already registered")
        if not source_types or not target_types:
            raise RegistrationError(
                f"Edge type '{name}' needs at least one source and one target type"
            )
        for t in list(source_types) + list(target_types):
            if t not in self._nodes:
                raise RegistrationError(
                    f"Edge type '{name}' references unregistered node type '{t}'"
                )
        shape = EdgeShape(
            edge_type=name,
            description=description,
            valid_source_types=list(source_types),
            valid_target_types=list(target_types),
        )
        self._edges[name] = shape
        return shape

    # ── introspection (read-only) ───────────────────────────────────────

    @property
    def node_types(self) -> list[str]:
        return sorted(self._nodes)

    @property
    def edge_types(self) -> list[str]:
        return sorted(self._edges)

    def get_node_shape(self, name: str) -> NodeShape | None:
        shape = self._nodes.get(name)
        return copy.deepcopy(shape) if shape else None

    def get_edge_shape(self, name: str) -> EdgeShape | None:
        shape = self._edges.get(name)
        return copy.deepcopy(shape) if shape else None

    # ── validation ──────────────────────────────────────────────────────

    def validate_node(self, node: dict[str, Any]) -> list[Violation]:
        """Validate one node dict ('id', 'type', properties). Strict."""
        node_id = str(node.get("id", "<unknown>"))
        node_type = node.get("type", "")
        if not node.get("id"):
            return [Violation(node_id, str(node_type), "ERROR", "Node has no 'id'")]
        if not node_type:
            return [Violation(node_id, "", "ERROR", "Node has no 'type'")]
        shape = self._nodes.get(node_type)
        if shape is None:
            return [Violation(
                node_id, str(node_type), "ERROR",
                f"Node type '{node_type}' is not registered",
            )]
        violations: list[Violation] = []
        for constraint in shape.properties:
            for v in _validate_property(
                node_id, node_type, constraint, node.get(constraint.name)
            ):
                # Strict mode: every property violation is an ERROR.
                v.severity = "ERROR"
                violations.append(v)
        if not shape.allow_extra_properties:
            known = {p.name for p in shape.properties} | {"id", "type"}
            for key in node:
                if key not in known:
                    violations.append(Violation(
                        node_id, node_type, "ERROR",
                        f"Unexpected property '{key}'", property_name=key,
                    ))
        return violations

    def validate_edge(
        self, source_type: str, relationship: str, target_type: str
    ) -> list[Violation]:
        """Validate an edge by its endpoint types. Strict."""
        shape = self._edges.get(relationship)
        if shape is None:
            return [Violation(
                "", source_type, "ERROR",
                f"Edge type '{relationship}' is not registered",
                edge_type=relationship,
            )]
        violations: list[Violation] = []
        if source_type not in shape.valid_source_types:
            violations.append(Violation(
                "", source_type, "ERROR",
                f"Edge '{relationship}' source type '{source_type}' not in "
                f"{shape.valid_source_types}", edge_type=relationship,
            ))
        if target_type not in shape.valid_target_types:
            violations.append(Violation(
                "", source_type, "ERROR",
                f"Edge '{relationship}' target type '{target_type}' not in "
                f"{shape.valid_target_types}", edge_type=relationship,
            ))
        return violations

    def validate_graph(self, graph_data: dict[str, Any]) -> ValidationReport:
        """Validate node_link_data style graph ('nodes', 'links'). Strict."""
        report = ValidationReport()
        lookup: dict[str, dict[str, Any]] = {}
        for node in graph_data.get("nodes", []):
            report.nodes_checked += 1
            vs = self.validate_node(node)
            report.violations.extend(vs)
            if not vs:
                report.nodes_valid += 1
            nid = node.get("id")
            if nid:
                if nid in lookup:
                    report.violations.append(Violation(
                        str(nid), str(node.get("type", "")), "ERROR",
                        f"Duplicate node id '{nid}'",
                    ))
                lookup[nid] = node
        for link in graph_data.get("links", []):
            report.edges_checked += 1
            source, target = link.get("source", ""), link.get("target", "")
            rel = link.get("relationship", "")
            vs = []
            if source not in lookup:
                vs.append(Violation(
                    str(source), "", "ERROR",
                    f"Edge source '{source}' not found", edge_type=rel,
                ))
            if target not in lookup:
                vs.append(Violation(
                    str(target), "", "ERROR",
                    f"Edge target '{target}' not found", edge_type=rel,
                ))
            if not vs:
                vs = self.validate_edge(
                    lookup[source].get("type", ""), rel,
                    lookup[target].get("type", ""),
                )
                for v in vs:
                    v.node_id = str(source)
            report.violations.extend(vs)
            if not vs:
                report.edges_valid += 1
        return report


# ── read-only query helpers ─────────────────────────────────────────────

def nodes_of_type(graph_data: dict[str, Any], node_type: str) -> list[dict[str, Any]]:
    """Return copies of all nodes of the given type."""
    return [
        copy.deepcopy(n) for n in graph_data.get("nodes", [])
        if n.get("type") == node_type
    ]


def find_nodes(
    graph_data: dict[str, Any],
    node_type: str | None = None,
    **properties: Any,
) -> list[dict[str, Any]]:
    """Return copies of nodes whose properties equal all given values.

    Use a property such as a tenant or version field to scope results.
    """
    out = []
    for n in graph_data.get("nodes", []):
        if node_type is not None and n.get("type") != node_type:
            continue
        if all(k in n and n[k] == v for k, v in properties.items()):
            out.append(copy.deepcopy(n))
    return out


def edges_of_type(graph_data: dict[str, Any], relationship: str) -> list[dict[str, Any]]:
    """Return copies of all links with the given relationship."""
    return [
        copy.deepcopy(e) for e in graph_data.get("links", [])
        if e.get("relationship") == relationship
    ]


def neighbors(
    graph_data: dict[str, Any],
    node_id: str,
    relationship: str | None = None,
    direction: str = "out",
) -> list[dict[str, Any]]:
    """Return copies of nodes linked to ``node_id``.

    direction: "out" (node is the source), "in" (node is the target) or "both".
    """
    if direction not in ("out", "in", "both"):
        raise ValueError("direction must be 'out', 'in' or 'both'")
    by_id = {
        n["id"]: n for n in graph_data.get("nodes", []) if n.get("id") is not None
    }
    ids: list[Any] = []
    for e in graph_data.get("links", []):
        if relationship is not None and e.get("relationship") != relationship:
            continue
        if direction in ("out", "both") and e.get("source") == node_id:
            ids.append(e.get("target"))
        if direction in ("in", "both") and e.get("target") == node_id:
            ids.append(e.get("source"))
    seen: set[Any] = set()
    out = []
    for i in ids:
        if i in by_id and i not in seen:
            seen.add(i)
            out.append(copy.deepcopy(by_id[i]))
    return out
