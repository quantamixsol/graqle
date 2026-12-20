"""REL-090-F1: graph readiness script (scratch-only, fail closed)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "graph_readiness.py"
_spec = importlib.util.spec_from_file_location("graph_readiness", _PATH)
gr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gr)


def _graph_json(n: int = 4) -> str:
    nodes = [{"id": f"n{i}", "label": f"node {i}", "type": "Thing",
              "description": f"description {i}"} for i in range(n)]
    links = [{"source": f"n{i}", "target": f"n{i + 1}", "relationship": "RELATES"}
             for i in range(n - 1)]
    return json.dumps({"directed": False, "multigraph": False, "graph": {},
                       "nodes": nodes, "links": links})


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_shared_neo4j_port_is_refused() -> None:
    with pytest.raises(SystemExit):
        gr.refuse_shared_neo4j("uri: bolt://localhost:7687")


def test_scratch_port_is_allowed() -> None:
    gr.refuse_shared_neo4j("uri: bolt://localhost:7690", None, "/tmp/copy.json")


def test_port_digits_inside_other_numbers_are_not_refused() -> None:
    gr.refuse_shared_neo4j("size: 176870")


@pytest.mark.parametrize("graph_block", [
    "graph:\n  connector: neo4j\n",
    "graph:\n  connector: neo4j\n  uri: bolt://localhost\n",
    "graph:\n  connector: neo4j\n  uri: bolt://live-hub.internal:7999\n",
    "graph:\n  connector: neo4j\n  uri: ${NEO4J_URI}\n",
    "graph:\n  connector: neo4j\n  uri: bolt://localhost:76900\n",
    "graph:\n  connector: neo4j\n  uri: bolt://localhost:7690\n",
])
def test_neo4j_without_explicit_scratch_uri_is_refused(graph_block: str) -> None:
    with pytest.raises(SystemExit):
        gr.refuse_unsafe_backend(graph_block)


def test_json_backend_and_no_config_are_allowed() -> None:
    gr.refuse_unsafe_backend("graph:\n  connector: networkx\n")
    gr.refuse_unsafe_backend(None)


def test_script_does_not_put_a_checkout_on_sys_path() -> None:
    source = _PATH.read_text(encoding="utf-8")
    assert "sys.path.insert" not in source and "sys.path.append" not in source


def test_bridge_probe_runs_isolated_outside_the_checkout(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}

    class _Run:
        returncode = 0
        stdout = "False\n"

    def fake_run(cmd, **kwargs):
        seen["cmd"], seen["cwd"] = cmd, kwargs["cwd"]
        return _Run()

    monkeypatch.setattr(gr.subprocess, "run", fake_run)
    assert gr._bridge_imported("off") is False
    assert "-I" in seen["cmd"]
    assert Path(seen["cwd"]).resolve() != _PATH.parents[1]


def test_unparseable_config_is_refused() -> None:
    with pytest.raises(SystemExit):
        gr.refuse_unsafe_backend("graph: [unclosed")


def test_graph_copy_is_required(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        gr.resolve_scratch_copy(str(tmp_path / "g.yaml"), None)
    with pytest.raises(SystemExit):
        gr.main(["--config", str(tmp_path / "g.yaml"), "--out", str(tmp_path / "o.json")])


def test_missing_copy_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        gr.resolve_scratch_copy(str(tmp_path / "g.yaml"), str(tmp_path / "none.json"))


def test_copy_equal_to_live_graph_is_refused(tmp_path: Path) -> None:
    live = tmp_path / "graqle.json"
    live.write_text(_graph_json(), encoding="utf-8")
    with pytest.raises(SystemExit):
        gr.resolve_scratch_copy(str(tmp_path / "graqle.yaml"), str(live))


def test_guard_turns_an_exception_into_a_failure() -> None:
    def boom() -> dict:
        raise RuntimeError("x")

    out = gr._guard(boom)
    assert out["status"] == gr.FAIL and "RuntimeError" in out["error"]


def test_health_counts_orphans() -> None:
    class N:
        chunks = [1]

    class E:
        source_id, target_id = "a", "b"

    class G:
        nodes = {"a": N(), "b": N(), "c": N()}
        edges = {"e": E()}

    out = gr.check_health(G())
    assert (out["nodes"], out["edges"], out["orphans"]) == (3, 1, 1)
    assert out["status"] == gr.PASS


def test_empty_graph_fails_health() -> None:
    class G:
        nodes: dict = {}
        edges: dict = {}

    assert gr.check_health(G())["status"] == gr.FAIL


def test_decision_layer_checks_pass() -> None:
    out = gr.check_decision_layer(require_layer=True)
    assert out["status"] == gr.PASS, out


def test_missing_layer_is_skipped_or_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real = builtins.__import__

    def fake(name, *a, **k):
        if name.startswith("graqle.assurance.decision_layer"):
            raise ImportError("absent")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    assert gr.check_decision_layer(False)["status"] == gr.SKIPPED
    assert gr.check_decision_layer(True)["status"] == gr.FAIL


def test_main_refuses_shared_config(tmp_path: Path) -> None:
    cfg = tmp_path / "g.yaml"
    cfg.write_text("graph:\n  connector: neo4j\n  uri: bolt://localhost:7687\n", encoding="utf-8")
    copy = tmp_path / "scratch" / "copy.json"
    copy.parent.mkdir()
    copy.write_text(_graph_json(), encoding="utf-8")
    with pytest.raises(SystemExit):
        gr.main(["--config", str(cfg), "--graph-copy", str(copy),
                 "--out", str(tmp_path / "o.json")])


def _scratch(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Return (config, scratch copy, decoy live graphqle.json in the CWD)."""
    cfg = tmp_path / "proj" / "graqle.yaml"
    cfg.parent.mkdir()
    cfg.write_text("graph:\n  connector: networkx\n", encoding="utf-8")
    copy = tmp_path / "scratch" / "copy.json"
    copy.parent.mkdir()
    copy.write_text(_graph_json(), encoding="utf-8")
    decoy = tmp_path / "cwd" / "graqle.json"
    decoy.parent.mkdir()
    decoy.write_text(_graph_json(3), encoding="utf-8")
    return cfg, copy, decoy


def test_server_binds_only_the_copy_and_decoy_cwd_graph_is_untouched(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    cfg, copy, decoy = _scratch(tmp_path)
    decoy_hash = _sha(decoy)
    monkeypatch.chdir(decoy.parent)
    server = gr._server(str(cfg), copy.resolve())
    assert Path(server._graph_file).resolve() == copy.resolve()
    out = asyncio.run(gr.check_learn_round_trip(server, copy.resolve()))
    assert _sha(decoy) == decoy_hash
    assert out["read_back_on_disk"] is True
    assert out["removed_on_disk"] is True and out["copy_restored_to_baseline"] is True
    assert out["save_status"] in ("ok", "OK", "SaveStatus.OK")
    assert isinstance(out["read_back_via_lessons"], bool)


def test_assert_scratch_bound_fails_when_graph_file_differs(tmp_path: Path) -> None:
    class S:
        _graph_file = str(tmp_path / "other.json")
        _graph = object()

    with pytest.raises(RuntimeError):
        gr.assert_scratch_bound(S(), (tmp_path / "copy.json").resolve())


def test_assert_scratch_bound_fails_with_backend_connector(tmp_path: Path) -> None:
    copy = (tmp_path / "copy.json").resolve()

    class G:
        _neo4j_connector = object()

    class S:
        _graph_file = str(copy)
        _graph = G()

    with pytest.raises(RuntimeError):
        gr.assert_scratch_bound(S(), copy)


def test_round_trip_fails_when_removal_is_not_saved(tmp_path: Path) -> None:
    import asyncio

    copy = (tmp_path / "copy.json")
    copy.write_text(_graph_json(), encoding="utf-8")
    copy = copy.resolve()

    class _Graph:
        def __init__(self) -> None:
            self.nodes: dict = {}
            self.edges: dict = {}

    class _Saved:
        recorded = False
        status = "SAVE_FAILED"

    class _Server:
        _graph_file = str(copy)
        _graph = _Graph()
        _session_started = True

        async def handle_tool(self, name: str, args: dict) -> str:
            if name == "graq_learn":
                data = json.loads(copy.read_text(encoding="utf-8"))
                data["nodes"].append({"id": "probe1", "label": "p"})
                copy.write_text(json.dumps(data), encoding="utf-8")
                return json.dumps({"recorded": True, "node_id": "probe1"})
            return json.dumps({"hits": ["probe1"]})

        def _load_graph(self):
            return self._graph

        def _save_graph(self, graph):
            return _Saved()  # never touches disk: node stays

    out = asyncio.run(gr.check_learn_round_trip(_Server(), copy))
    assert out["status"] == gr.FAIL
    assert out["removed_on_disk"] is False


def test_round_trip_fails_when_lessons_do_not_return_the_node(tmp_path: Path) -> None:
    import asyncio

    cfg, copy, _decoy = _scratch(tmp_path)
    server = gr._server(str(cfg), copy.resolve())
    real = server.handle_tool

    async def silent(name: str, args: dict) -> str:
        if name in ("graq_lessons", "graq_context"):
            return json.dumps({"lessons": []})
        return await real(name, args)

    server.handle_tool = silent
    out = asyncio.run(gr.check_learn_round_trip(server, copy.resolve()))
    assert out["status"] == gr.FAIL
    assert out["read_back_via_lessons"] is False and out["read_back_via_context"] is False
    assert out["copy_restored_to_baseline"] is True


def test_run_all_report_and_skip_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, copy, decoy = _scratch(tmp_path)
    decoy_hash = _sha(decoy)
    monkeypatch.chdir(decoy.parent)
    report = gr.run_all(str(cfg), str(copy), skip_reason=True, require_layer=False)
    assert report["graph_copy"] == str(copy.resolve())
    assert report["provenance_root"] == str(copy.resolve().parent)
    assert report["checks"]["learn_round_trip"]["status"] in (gr.PASS, gr.FAIL)
    assert report["checks"]["reason_smoke"]["status"] == gr.SKIPPED
    assert report["verdict"] in ("FAIL", "FAIL_SKIPS")
    allowed = gr.run_all(str(cfg), str(copy), skip_reason=True, require_layer=False,
                         allow_skips=True)
    assert allowed["verdict"] in ("FAIL", "PASS_WITH_SKIPS")
    assert _sha(decoy) == decoy_hash


def test_main_writes_report_and_exit_code_fails_on_skips(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, copy, decoy = _scratch(tmp_path)
    monkeypatch.chdir(decoy.parent)
    out = tmp_path / "report.json"
    code = gr.main(["--config", str(cfg), "--graph-copy", str(copy),
                    "--out", str(out), "--skip-reason"])
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["verdict"] != "PASS"
    assert code == 1
