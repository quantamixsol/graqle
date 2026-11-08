"""CR-INFRA-02g: one path-confinement suite, run against single-server mode AND hub mode.

Real ``KogniDevServer`` instances behind the real HTTP app; the same assertions hold in both modes
because both use the shared ``mcp_workspace`` confinement.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from graqle.core.graph import Graqle
from graqle.plugins import mcp_http_transport as t
from graqle.plugins.mcp_dev_server import KogniDevServer
from graqle.plugins.mcp_project_hub import HubSettings, ProjectHub, ProjectSpec
from graqle.plugins.mcp_workspace import WORKSPACE_HEADER, encode_root

MARKER_B = "TOPSECRET-OF-B"


def _make_project(root: Path, name: str) -> None:
    root.mkdir()
    g = Graqle()
    g.add_node_simple(f"node_{name}", label=name, description=f"only in {name}")
    g.to_json(str(root / "graqle.json"))
    (root / "notes.txt").write_text(f"inside-{name}\n", encoding="utf-8")


@pytest.fixture(params=["single", "hub"])
def env(request, tmp_path, monkeypatch):
    """(client, tmp_path, project_header_for_A) for the parametrised mode."""
    monkeypatch.setenv("GRAQLE_DISABLE_BACKGROUND_GROW", "1")
    monkeypatch.chdir(tmp_path)
    a, b = tmp_path / "pa", tmp_path / "pb"
    _make_project(a, "a")
    _make_project(b, "b")
    (b / "secret.txt").write_text(MARKER_B, encoding="utf-8")
    (a / "link_to_b").symlink_to(b / "secret.txt")
    (a / "dir_link_to_b").symlink_to(b, target_is_directory=True)
    roots = [tmp_path.resolve()]
    if request.param == "single":
        server = KogniDevServer(config_path=str(a / "none.yaml"))
        with TestClient(t.create_app(server, allowed_roots=roots)) as c:
            yield c, tmp_path, {}
        return
    specs = {
        n: ProjectSpec(name=n, root=(tmp_path / f"p{n}").resolve(), config=str(tmp_path / f"p{n}" / "none.yaml"))
        for n in ("a", "b")
    }
    hub = ProjectHub(HubSettings(specs), lambda s: KogniDevServer(config_path=s.config))
    with TestClient(t.create_app(hub=hub, allowed_roots=roots)) as c:
        yield c, tmp_path, {t.PROJECT_HEADER: "a"}


def _init(client, root: Path | None, extra: dict[str, str]):
    headers = dict(extra)
    if root is not None:
        headers[WORKSPACE_HEADER] = encode_root(str(root))
    return client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})


def _call(client, headers: dict[str, str], name: str, args: dict) -> dict:
    body = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": args}}
    for _ in range(100):  # hub mode answers PROJECT_LOADING while a graph loads
        result = client.post("/mcp", headers=headers, json=body).json()["result"]
        if not result["content"][0]["text"].startswith("PROJECT_LOADING"):
            return result
        time.sleep(0.05)
    raise AssertionError("project never finished loading")


def _open(client, root: Path, extra: dict[str, str]) -> dict[str, str]:
    r = _init(client, root, extra)
    assert r.status_code == 200, r.text
    h = {**extra, t.SESSION_HEADER: r.headers[t.SESSION_HEADER], WORKSPACE_HEADER: encode_root(str(root))}
    _call(client, h, "graq_lifecycle", {"event": "session_start"})
    _call(client, h, "graq_plan", {"goal": "x", "dry_run": True})
    return h


def _text(result: dict) -> str:
    return result["content"][0]["text"]


def _refused(result: dict) -> bool:
    return bool(result.get("isError")) and ("escapes" in _text(result) or "'..'" in _text(result))


def test_in_root_read_still_works(env):
    c, tmp, extra = env
    h = _open(c, (tmp / "pa").resolve(), extra)
    assert "inside-a" in _text(_call(c, h, "graq_read", {"file_path": "notes.txt"}))


@pytest.mark.parametrize("which", ["dotdot", "absolute", "symlink", "symlink_dir"])
def test_read_escape_refused(env, which):
    c, tmp, extra = env
    h = _open(c, (tmp / "pa").resolve(), extra)
    target = {
        "dotdot": "../pb/secret.txt",
        "absolute": str((tmp / "pb" / "secret.txt").resolve()),
        "symlink": "link_to_b",
        "symlink_dir": "dir_link_to_b/secret.txt",
    }[which]
    result = _call(c, h, "graq_read", {"file_path": target})
    assert _refused(result), result
    assert MARKER_B not in json.dumps(result)


def test_write_escape_refused_and_nothing_written(env):
    c, tmp, extra = env
    h = _open(c, (tmp / "pa").resolve(), extra)
    for target in ("../pb/evil.txt", str((tmp / "pb" / "evil2.txt").resolve()), "dir_link_to_b/evil3.txt"):
        result = _call(c, h, "graq_write", {"file_path": target, "content": "x", "dry_run": False})
        assert _refused(result), (target, result)
    assert not list((tmp / "pb").glob("evil*"))


@pytest.mark.parametrize("tool", ["graq_glob", "graq_grep"])
def test_glob_and_grep_cannot_reach_other_root(env, tool):
    c, tmp, extra = env
    h = _open(c, (tmp / "pa").resolve(), extra)
    args = {"pattern": "*.txt"} if tool == "graq_glob" else {"pattern": MARKER_B}
    for target in (str((tmp / "pb").resolve()), "../pb", "dir_link_to_b"):
        result = _call(c, h, tool, {**args, "path": target})
        assert _refused(result), (target, result)
        assert MARKER_B not in json.dumps(result)


def test_unbound_root_refused_at_initialize(env):
    c, _, extra = env
    assert _init(c, None, extra).status_code == 403


def test_root_cannot_change_after_binding(env):
    c, tmp, extra = env
    h = _open(c, (tmp / "pa").resolve(), extra)
    swap = {**h, WORKSPACE_HEADER: encode_root(str((tmp / "pb").resolve()))}
    body = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "graq_read", "arguments": {"file_path": "secret.txt"}}}
    assert c.post("/mcp", headers=swap, json=body).status_code == 403


def test_call_without_session_refused(env):
    c, _, extra = env
    body = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "graq_read", "arguments": {"file_path": "x"}}}
    assert c.post("/mcp", headers=extra, json=body).status_code == 400


def test_root_outside_allowed_roots_refused(env, tmp_path_factory):
    c, _, extra = env
    outside = tmp_path_factory.mktemp("elsewhere")
    assert _init(c, outside.resolve(), extra).status_code == 403


def test_hub_session_cannot_bind_to_another_projects_root(env):
    c, tmp, extra = env
    if not extra:
        pytest.skip("hub-only: a single server has no project binding")
    # B's directory and the common parent are inside --allowed-roots but outside project A.
    assert _init(c, (tmp / "pb").resolve(), extra).status_code == 403
    assert _init(c, tmp.resolve(), extra).status_code == 403
    assert _init(c, (tmp / "pa").resolve(), extra).status_code == 200


@pytest.mark.parametrize("bad_args", [["x"], "x", 7])
def test_non_object_tool_arguments_fail_closed(env, bad_args):
    c, tmp, extra = env
    h = _open(c, (tmp / "pa").resolve(), extra)
    result = _call(c, h, "graq_read", bad_args)
    assert result.get("isError"), result
    assert "must be an object" in _text(result), result
    assert "inside-a" not in json.dumps(result)
