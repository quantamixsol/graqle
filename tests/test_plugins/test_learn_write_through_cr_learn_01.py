"""CR-LEARN-01 (items 1, 2, 5): knowledge learn ids, tags, severity, surfacing."""

from __future__ import annotations

import asyncio
import hashlib
import json

import pytest

from graqle.core.graph import Graqle
from graqle.plugins.mcp_dev_server import KogniDevServer


class _SpyConnector:
    def __init__(self):
        self.saved_nodes = {}
        self.calls = 0

    def save(self, nodes, edges):
        self.calls += 1
        self.saved_nodes.update(nodes)


def _server():
    s = KogniDevServer.__new__(KogniDevServer)
    s._graph_file = "neo4j://bolt://localhost:7687"
    g = Graqle(nodes={}, edges={})
    spy = _SpyConnector()
    g._neo4j_connector = spy
    s._graph = g
    s._kg_load_state = "LOADED"
    s._load_graph = lambda: g  # type: ignore[method-assign]
    return s, g, spy


def _learn(s, **kw):
    return json.loads(asyncio.run(s._handle_learn_knowledge(kw)))


def test_id_is_full_content_hash_without_timestamp():
    s, g, _ = _server()
    resp = _learn(s, description="rule A", domain="ops")
    expected = hashlib.sha256("9:KNOWLEDGE3:ops6:rule A".encode()).hexdigest()
    assert resp["node_id"] == f"knowledge_{expected}"
    assert resp["checksum"] == expected
    assert len(expected) == 64


def test_same_second_different_content_does_not_overwrite():
    s, g, _ = _server()
    a = _learn(s, description="lesson one", domain="ops")
    b = _learn(s, description="lesson two", domain="ops")
    assert a["node_id"] != b["node_id"]
    assert a["node_id"] in g.nodes and b["node_id"] in g.nodes


def test_relearn_is_noop_returning_existing_id():
    s, g, spy = _server()
    a = _learn(s, description="same lesson", domain="ops")
    calls = spy.calls
    b = _learn(s, description="same lesson", domain="ops")
    assert b["recorded"] is True and b["deduplicated"] is True
    assert b["node_id"] == a["node_id"]
    assert spy.calls == calls
    assert len(g.nodes) == 1


def test_failed_save_rolls_back_node_so_retry_is_not_deduplicated():
    from graqle.plugins.mcp_dev_server import SaveGraphResult, SaveStatus

    s, g, _ = _server()
    s._save_graph = lambda graph: SaveGraphResult(SaveStatus.SAVE_FAILED)  # type: ignore[method-assign]
    a = _learn(s, description="flaky lesson", domain="ops")
    assert a["recorded"] is False
    assert g.nodes == {}
    s._save_graph = lambda graph: SaveGraphResult(SaveStatus.OK)  # type: ignore[method-assign]
    b = _learn(s, description="flaky lesson", domain="ops")
    assert b["recorded"] is True and "deduplicated" not in b
    assert b["persisted"] is True


def test_tags_persisted_on_node_and_sent_to_backend():
    s, g, spy = _server()
    resp = _learn(s, description="tagged", domain="ops", tags=["a", "b"])
    assert g.nodes[resp["node_id"]].properties["tags"] == ["a", "b"]
    assert spy.saved_nodes[resp["node_id"]]["properties"]["tags"] == ["a", "b"]


def test_invalid_tags_rejected_fail_closed():
    s, g, spy = _server()
    resp = _learn(s, description="bad tags", tags=[1, 2])
    assert resp["recorded"] is False and resp["error_code"] == "INVALID_TAGS"
    assert not g.nodes and spy.calls == 0


def test_non_string_domain_rejected_fail_closed():
    s, g, spy = _server()
    for bad in (123, ["ops"], {"a": 1}, ""):
        resp = _learn(s, description="bad domain", domain=bad)
        assert resp["recorded"] is False and resp["error_code"] == "INVALID_DOMAIN"
    assert not g.nodes and spy.calls == 0


def test_invalid_severity_rejected_fail_closed():
    s, g, spy = _server()
    resp = _learn(s, description="x", severity="URGENT")
    assert resp["recorded"] is False and resp["error_code"] == "INVALID_SEVERITY"
    assert not g.nodes and spy.calls == 0


def test_reply_carries_write_through_fields():
    s, g, spy = _server()
    resp = _learn(s, description="reply", severity="high")
    assert resp["persisted"] is True and resp["committed_at"]
    assert resp["severity"] == "HIGH"
    assert spy.calls == 1


def test_backend_failure_returns_recorded_false():
    s, g, spy = _server()

    def boom(nodes, edges):
        raise RuntimeError("down")

    spy.save = boom  # type: ignore[method-assign]
    resp = _learn(s, description="will fail", severity="HIGH")
    assert resp["recorded"] is False and resp["error_code"] == "SAVE_FAILED"


def test_knowledge_with_severity_surfaces_in_lessons_view():
    s, g, _ = _server()
    sev = _learn(s, description="always rebase unionised changelog", severity="CRITICAL")
    _learn(s, description="plain fact about changelog")  # no severity
    found = s._find_lesson_nodes("changelog", severity_filter="all")
    ids = [r["id"] for r in found]
    assert sev["node_id"] in ids
    assert len(ids) == 1
    assert found[0]["severity"] == "CRITICAL"


@pytest.mark.parametrize("flag", [None, "1"])
def test_hash_is_length_prefixed_regardless_of_hub_cwd_lease(monkeypatch, flag):
    """B-8: the hub-lease flag no longer changes the content hash."""
    if flag is None:
        monkeypatch.delenv("GRAQLE_HUB_CWD_LEASE", raising=False)
    else:
        monkeypatch.setenv("GRAQLE_HUB_CWD_LEASE", flag)
    s, g, _ = _server()
    a = _learn(s, description="bc", domain="a")
    assert a["checksum"] == hashlib.sha256(b"9:KNOWLEDGE1:a2:bc").hexdigest()
    assert a["node_id"] == f"knowledge_{a['checksum']}"


def test_existing_legacy_node_dedups_flag_on(monkeypatch):
    from graqle.core.node import CogniNode

    monkeypatch.setenv("GRAQLE_HUB_CWD_LEASE", "1")
    s, g, _ = _server()
    legacy = hashlib.sha256(b"KNOWLEDGEopsold fact").hexdigest()
    g.add_node(
        CogniNode(
            id=f"knowledge_{legacy}", label="old", entity_type="KNOWLEDGE",
            description="old fact", properties={"created": "20260101T000000", "domain": "ops"},
        )
    )
    resp = _learn(s, description="old fact", domain="ops")
    assert resp["deduplicated"] is True and resp["node_id"] == f"knowledge_{legacy}"
    assert len(g.nodes) == 1


def test_dedup_persisted_reflects_real_state():
    s, g, _ = _server()
    a = _learn(s, description="saved fact", domain="ops")
    assert _learn(s, description="saved fact", domain="ops")["persisted"] is True
    # A node present in memory that this server never saved durably.
    s._learn_persisted_ids.discard(a["node_id"])
    assert _learn(s, description="saved fact", domain="ops")["persisted"] is False
