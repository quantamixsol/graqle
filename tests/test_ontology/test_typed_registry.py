"""Tests for graqle.ontology.typed_registry (REL-089-P4 / TG-55)."""

from __future__ import annotations

import copy

import pytest

from graqle.ontology import schema
from graqle.ontology.schema import PropertyConstraint
from graqle.ontology.typed_registry import (
    RegistrationError,
    TypedRegistry,
    edges_of_type,
    find_nodes,
    neighbors,
    nodes_of_type,
)


@pytest.fixture
def reg() -> TypedRegistry:
    r = TypedRegistry()
    r.register_node_type("Widget", [
        PropertyConstraint("id", required=True),
        PropertyConstraint("size", prop_type="int"),
        PropertyConstraint("tenant"),
    ])
    r.register_node_type("Gadget", [PropertyConstraint("id", required=True)],
                         allow_extra_properties=False)
    r.register_edge_type("linksTo", ["Widget"], ["Gadget"])
    return r


@pytest.fixture
def graph() -> dict:
    return {
        "nodes": [
            {"id": "w1", "type": "Widget", "size": 3, "tenant": "a"},
            {"id": "w2", "type": "Widget", "size": 5, "tenant": "b"},
            {"id": "g1", "type": "Gadget"},
        ],
        "links": [
            {"source": "w1", "target": "g1", "relationship": "linksTo"},
            {"source": "w2", "target": "g1", "relationship": "linksTo"},
        ],
    }


def test_no_default_types():
    r = TypedRegistry()
    assert r.node_types == []
    assert r.edge_types == []


def test_registration_does_not_touch_global_tables():
    before_n, before_e = set(schema.NODE_SHAPES), set(schema.EDGE_SHAPES)
    r = TypedRegistry()
    r.register_node_type("Isolated")
    assert set(schema.NODE_SHAPES) == before_n
    assert set(schema.EDGE_SHAPES) == before_e


@pytest.mark.parametrize("bad", ["", "1abc", "has space", "a-b", "x" * 65, None, 5])
def test_invalid_names_rejected(bad):
    with pytest.raises(RegistrationError):
        TypedRegistry().register_node_type(bad)
    with pytest.raises(RegistrationError):
        TypedRegistry().register_edge_type(bad, ["A"], ["A"])


def test_duplicate_registration_rejected(reg):
    with pytest.raises(RegistrationError):
        reg.register_node_type("Widget")
    with pytest.raises(RegistrationError):
        reg.register_edge_type("linksTo", ["Widget"], ["Gadget"])


def test_edge_requires_registered_nodes(reg):
    with pytest.raises(RegistrationError):
        reg.register_edge_type("e", ["Widget"], ["Nope"])
    with pytest.raises(RegistrationError):
        reg.register_edge_type("e", [], ["Gadget"])


def test_bad_property_definitions_rejected():
    r = TypedRegistry()
    with pytest.raises(RegistrationError):
        r.register_node_type("A", [PropertyConstraint("p", prop_type="weird")])
    with pytest.raises(RegistrationError):
        r.register_node_type("B", [PropertyConstraint("p"), PropertyConstraint("p")])
    with pytest.raises(RegistrationError):
        r.register_node_type("C", [PropertyConstraint("p", pattern="(")])
    with pytest.raises(RegistrationError):
        r.register_node_type("D", ["not a constraint"])  # type: ignore[list-item]
    assert r.node_types == []


def test_valid_graph_passes(reg, graph):
    report = reg.validate_graph(graph)
    assert report.is_valid
    assert report.violations == []
    assert (report.nodes_valid, report.edges_valid) == (3, 2)


def test_unregistered_node_type_is_error(reg):
    vs = reg.validate_node({"id": "x", "type": "Unknown"})
    assert vs and vs[0].severity == "ERROR"


def test_missing_id_or_type_is_error(reg):
    assert reg.validate_node({"type": "Widget"})[0].severity == "ERROR"
    assert reg.validate_node({"id": "x"})[0].severity == "ERROR"


def test_property_violations_are_errors(reg):
    vs = reg.validate_node({"id": "w", "type": "Widget", "size": "big"})
    assert vs and all(v.severity == "ERROR" for v in vs)


def test_required_property_missing(reg):
    r = TypedRegistry()
    r.register_node_type("Req", [PropertyConstraint("owner", required=True)])
    assert r.validate_node({"id": "n", "type": "Req"})


def test_extra_properties_blocked_when_disallowed(reg):
    vs = reg.validate_node({"id": "g", "type": "Gadget", "extra": 1})
    assert vs and vs[0].property_name == "extra"


def test_edge_violations(reg, graph):
    bad = copy.deepcopy(graph)
    bad["links"].append({"source": "g1", "target": "w1", "relationship": "linksTo"})
    bad["links"].append({"source": "w1", "target": "g1", "relationship": "unknownRel"})
    bad["links"].append({"source": "w1", "target": "ghost", "relationship": "linksTo"})
    bad["links"].append({"source": "w1", "target": "g1"})
    report = reg.validate_graph(bad)
    assert not report.is_valid
    assert report.edges_checked == 6
    assert report.edges_valid == 2


def test_duplicate_node_id_is_error(reg, graph):
    graph["nodes"].append({"id": "w1", "type": "Widget"})
    assert not reg.validate_graph(graph).is_valid


def test_empty_graph_is_valid(reg):
    assert reg.validate_graph({}).is_valid


def test_shape_getters_return_copies(reg):
    shape = reg.get_node_shape("Widget")
    shape.properties.clear()
    assert reg.get_node_shape("Widget").properties
    assert reg.get_node_shape("nope") is None
    assert reg.get_edge_shape("nope") is None


def test_queries_are_read_only_and_return_copies(graph):
    snapshot = copy.deepcopy(graph)
    got = nodes_of_type(graph, "Widget")
    got[0]["size"] = 999
    find_nodes(graph, "Widget", tenant="a")[0]["tenant"] = "z"
    edges_of_type(graph, "linksTo")[0]["target"] = "z"
    neighbors(graph, "w1")[0]["id"] = "z"
    assert graph == snapshot


def test_query_results(graph):
    assert [n["id"] for n in nodes_of_type(graph, "Widget")] == ["w1", "w2"]
    assert [n["id"] for n in find_nodes(graph, tenant="b")] == ["w2"]
    assert find_nodes(graph, "Gadget", tenant="b") == []
    assert len(edges_of_type(graph, "linksTo")) == 2
    assert edges_of_type(graph, "other") == []
    assert [n["id"] for n in neighbors(graph, "w1")] == ["g1"]
    assert [n["id"] for n in neighbors(graph, "g1", direction="in")] == ["w1", "w2"]
    assert len(neighbors(graph, "g1", "linksTo", "both")) == 2
    assert neighbors(graph, "g1") == []
    assert neighbors(graph, "w1", "other") == []


def test_neighbors_ignores_nodes_without_id(graph):
    graph["nodes"].append({"type": "Gadget"})
    graph["links"].append({"source": "w1", "target": None, "relationship": "linksTo"})
    assert [n["id"] for n in neighbors(graph, "w1")] == ["g1"]


def test_neighbors_bad_direction(graph):
    with pytest.raises(ValueError):
        neighbors(graph, "w1", direction="sideways")
