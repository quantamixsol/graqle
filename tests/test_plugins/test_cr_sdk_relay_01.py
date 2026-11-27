"""CR-SDK-RELAY-01: hybrid relay defects (literal edit writes[], file mode, probe path, review)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import types
from pathlib import Path

import pytest

from graqle.plugins.mcp_dev_server import KogniDevServer
from graqle.plugins.mcp_relay_gate import _probe_path, content_scan
from graqle.plugins.mcp_relay_hybrid import HybridDispatcher
from graqle.plugins.mcp_relay_local import write_atomic

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")


def _mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


@posix_only
def test_write_atomic_keeps_restrictive_mode(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("old")
    f.chmod(0o600)
    write_atomic(f, "new")
    assert f.read_text() == "new"
    assert _mode(f) == 0o600  # never widened (1b)


@posix_only
def test_write_atomic_keeps_group_readable_mode(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("old")
    f.chmod(0o664)
    write_atomic(f, "new")
    assert _mode(f) == 0o664  # 1c: hub user can read it


@posix_only
def test_write_atomic_new_file_is_0600(tmp_path):
    f = tmp_path / "sub" / "new.txt"
    write_atomic(f, "x")
    assert _mode(f) == 0o600


def _literal(tmp_path, dry_run):
    target = tmp_path / "f.txt"
    target.write_text("hello world\n")
    fake = types.SimpleNamespace(_config=None)
    out = asyncio.run(KogniDevServer._handle_edit_literal(
        fake, file_path=str(target), old_content="world", new_content="relay", dry_run=dry_run,
    ))
    return target, json.loads(out)


def test_literal_dry_run_returns_writes(tmp_path):
    target, body = _literal(tmp_path, dry_run=True)
    assert body["writes"] == [{"file_path": str(target), "content": "hello relay\n"}]
    assert target.read_text() == "hello world\n"  # dry run leaves the file alone


def test_literal_dry_run_existing_keys_golden_parity(tmp_path):
    """M-1: ``writes`` is purely additive; the pre-existing keys are unchanged."""
    target, body = _literal(tmp_path, dry_run=True)
    legacy = {k: v for k, v in body.items() if k != "writes"}
    assert json.dumps(legacy, sort_keys=True) == json.dumps({
        "success": True,
        "strategy": "literal",
        "dry_run": True,
        "file_path": str(target),
        "matches": 1,
        "lines_changed": 0,
        "bytes_delta": 0,
    }, sort_keys=True)


def test_literal_real_edit_still_writes(tmp_path):
    target, body = _literal(tmp_path, dry_run=False)
    assert body["disk_verified"] is True
    assert target.read_text() == "hello relay\n"


def test_probe_path_uses_resolved_graph_root(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    server = types.SimpleNamespace(_graph_file=str(link / "graqle.json"))
    other = tmp_path / "session"
    probe = _probe_path(server, other)
    assert probe == Path(os.path.realpath(real)) / ".graqle" / "relay-gate-probe.txt"


@pytest.mark.parametrize(
    "uri",
    ["neo4j://localhost", "bolt://localhost:7687", "neptune://host", "memgraph://host"],
)
def test_probe_path_backend_graph_falls_back_to_session_root(tmp_path, uri):
    server = types.SimpleNamespace(_graph_file=uri)
    probe = _probe_path(server, tmp_path)
    assert probe.parent.parent == Path(os.path.realpath(tmp_path))


def test_content_scan_probes_graph_root_and_still_refuses_bad_content(tmp_path):
    seen = {}

    class Srv:
        _graph_file = str(tmp_path / "graph" / "graqle.json")

        async def _handle_write(self, args):
            seen["path"] = args["file_path"]
            if "BADCONTENT" in args["content"]:
                return json.dumps({"error": "PATENT_" + "GATE", "message": "blocked"})
            return json.dumps({"dry_run": True})

    from graqle.plugins.mcp_session_state import SessionState

    state = SessionState()
    ok = asyncio.run(content_scan(Srv(), state, {"content": "fine"}, tmp_path / "session"))
    assert ok["allow"] is True
    assert seen["path"].startswith(os.path.realpath(tmp_path / "graph"))
    bad = asyncio.run(content_scan(Srv(), state, {"content": "BADCONTENT"}, tmp_path / "session"))
    assert bad["allow"] is False  # 2b: fail closed


def _real_hub(graph_root: Path):
    """A hub stand-in whose _handle_write is the REAL one, anchored at graph_root."""
    srv = types.SimpleNamespace(_graph_file=str(graph_root / "graqle.json"), _config=None)
    srv._handle_write = types.MethodType(KogniDevServer._handle_write, srv)
    srv._post_write_kg_sync = lambda _p: False
    return srv


def test_2a_real_write_handler_accepts_probe_and_write_outside_session_root(tmp_path):
    # 2a: probe goes through the REAL _handle_write confinement (not a mock)
    from graqle.plugins.mcp_session_state import SessionState

    graph_root = tmp_path / "graph"
    graph_root.mkdir()
    session_root = tmp_path / "ws"
    session_root.mkdir()
    srv = _real_hub(graph_root)
    ok = asyncio.run(content_scan(srv, SessionState(), {"content": "fine"}, session_root))
    assert ok["allow"] is True, ok
    assert not (graph_root / ".graqle" / "relay-gate-probe.txt").exists()  # dry run: nothing written
    # a real graq_write to a workspace path under the same root now succeeds
    target = graph_root / "work" / "new.txt"
    out = json.loads(asyncio.run(srv._handle_write(
        {"file_path": str(target), "content": "hello\n", "dry_run": False},
    )))
    assert out.get("written") is True, out
    assert target.read_text() == "hello\n"


def test_2a_real_write_handler_still_refuses_trade_secret_content(tmp_path):
    from graqle.plugins.mcp_session_state import SessionState

    graph_root = tmp_path / "graph"
    graph_root.mkdir()
    srv = _real_hub(graph_root)
    bad = asyncio.run(content_scan(srv, SessionState(), {"content": "x = theta_" + "fold"}, tmp_path))
    assert bad["allow"] is False  # fail closed through the real scan
    assert "PATENT_" + "GATE" in bad["reason"]


def test_2c_write_path_symlink_escape_is_refused(tmp_path):
    # 2c on the write path: the real handler resolves symlinks before containment
    graph_root = tmp_path / "graph"
    graph_root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (graph_root / "link").symlink_to(outside)
    srv = _real_hub(graph_root)
    out = json.loads(asyncio.run(srv._handle_write(
        {"file_path": str(graph_root / "link" / "evil.txt"), "content": "x", "dry_run": False},
    )))
    assert "escapes project root" in out.get("error", ""), out
    assert not (outside / "evil.txt").exists()


def test_review_forwards_confined_file_content(tmp_path):
    (tmp_path / "m.py").write_text("print('hi')\n")
    sent = {}

    def forward(msg):
        sent["args"] = msg["params"]["arguments"]
        return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "{}"}]}}

    d = HybridDispatcher(tmp_path, forward, lambda *a, **k: {})
    d.handle({"id": 1, "params": {"name": "graq_review", "arguments": {"file_path": str(tmp_path / "m.py")}}})
    assert sent["args"]["file_path"] == "m.py"
    assert sent["args"]["local_files"] == {"m.py": "print('hi')\n"}


def test_review_outside_workspace_is_refused(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (tmp_path / "secret.txt").write_text("nope")
    (ws / "link.txt").symlink_to(tmp_path / "secret.txt")
    called = []
    d = HybridDispatcher(ws, lambda m: called.append(m), lambda *a, **k: {})
    reply = d.handle({"id": 1, "params": {"name": "graq_review", "arguments": {"file_path": str(ws / "link.txt")}}})
    assert reply["result"]["isError"] is True  # 2c: symlink escape refused
    assert not called


def test_hub_review_uses_attached_local_files():
    fake = types.SimpleNamespace()

    def boom(_):
        raise PermissionError("must not resolve against the hub root")

    fake._resolve_file_path = boom
    fake._load_graph = lambda: None
    # Reaching past content gathering is enough: the review must not hit access_denied.
    out = asyncio.run(KogniDevServer._handle_review(
        fake, {"file_path": "m.py", "local_files": {"m.py": "x = 1\n"}, "diff": ""},
    ))
    assert "access_denied" not in out
