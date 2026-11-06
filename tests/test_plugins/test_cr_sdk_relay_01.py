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
def test_write_atomic_new_file_is_0664(tmp_path):
    f = tmp_path / "sub" / "new.txt"
    write_atomic(f, "x")
    assert _mode(f) == 0o664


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


def test_probe_path_backend_graph_falls_back_to_session_root(tmp_path):
    server = types.SimpleNamespace(_graph_file="neo4j://localhost")
    probe = _probe_path(server, tmp_path)
    assert probe.parent.parent == Path(os.path.realpath(tmp_path))


def test_content_scan_probes_graph_root_and_still_refuses_bad_content(tmp_path):
    seen = {}

    class Srv:
        _graph_file = str(tmp_path / "graph" / "graqle.json")

        async def _handle_write(self, args):
            seen["path"] = args["file_path"]
            if "BADCONTENT" in args["content"]:
                return json.dumps({"error": "PATENT_GATE", "message": "blocked"})
            return json.dumps({"dry_run": True})

    from graqle.plugins.mcp_session_state import SessionState

    state = SessionState()
    ok = asyncio.run(content_scan(Srv(), state, {"content": "fine"}, tmp_path / "session"))
    assert ok["allow"] is True
    assert seen["path"].startswith(os.path.realpath(tmp_path / "graph"))
    bad = asyncio.run(content_scan(Srv(), state, {"content": "BADCONTENT"}, tmp_path / "session"))
    assert bad["allow"] is False  # 2b: fail closed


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
