"""REL-090-F1: graph readiness script (scratch-only, fail closed)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "graph_readiness.py"
_spec = importlib.util.spec_from_file_location("graph_readiness", _PATH)
gr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gr)


def test_shared_neo4j_port_is_refused() -> None:
    with pytest.raises(SystemExit):
        gr.refuse_shared_neo4j("uri: bolt://localhost:7687")


def test_scratch_port_is_allowed() -> None:
    gr.refuse_shared_neo4j("uri: bolt://localhost:7690", None, "/tmp/copy.json")


def test_port_digits_inside_other_numbers_are_not_refused() -> None:
    gr.refuse_shared_neo4j("size: 176870")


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
    cfg.write_text("neo4j:\n  uri: bolt://localhost:7687\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        gr.main(["--config", str(cfg), "--out", str(tmp_path / "o.json")])
