"""CR-019 AC-1, AC-2, AC-21 — gold labels, additive runner fields, no scoring constants."""

from __future__ import annotations

import ast
import asyncio
import hashlib
import pathlib
from types import SimpleNamespace

import networkx as nx
import pytest

import graqle.benchmarks.benchmark_runner as br
from graqle.benchmarks.dag.gold import (
    LabelError,
    edges_among,
    gold_from_euregqa,
    gold_from_hotpotqa,
    gold_from_multigov,
    labels_version,
)

ROOT = pathlib.Path(__file__).resolve().parents[2]

# ── gold labels ───────────────────────────────────────────────────────────────


def test_hotpotqa_gold_uses_sanitised_titles_and_all_pairs() -> None:
    q = SimpleNamespace(gold_titles={"Ada Lovelace", "Analytical Engine (1837)"})
    ids, edges = gold_from_hotpotqa(q)
    assert ids == {"Ada_Lovelace", "Analytical_Engine_1837"}
    assert edges == {("Ada_Lovelace", "Analytical_Engine_1837")}


def test_multigov_gold_path_is_kg_edges_among_key_nodes() -> None:
    kg = nx.Graph([("a", "b"), ("b", "z")])
    ids, edges = gold_from_multigov(SimpleNamespace(key_nodes=["a", "b", "c"]), kg)
    assert ids == {"a", "b", "c"} and edges == {("a", "b")}


def test_euregqa_maps_articles_and_fails_closed_on_unmapped() -> None:
    mapping = {"Article 13": "n13", "Article 14": "n14"}
    kg = nx.Graph([("n13", "n14")])
    ids, edges = gold_from_euregqa(
        {"id": "q1", "source_articles": ["Article 13", "Article 14"]}, mapping, kg
    )
    assert ids == {"n13", "n14"} and edges == {("n13", "n14")}
    with pytest.raises(LabelError) as err:
        gold_from_euregqa(
            {"id": "q2", "source_articles": ["Article 13", "Article 99"]}, mapping, kg
        )
    assert err.value.question_id == "q2" and err.value.missing == ["Article 99"]
    with pytest.raises(LabelError):
        gold_from_euregqa({"id": "q3", "source_articles": []}, mapping, kg)


def test_edges_among_is_ordered_and_deduplicated() -> None:
    kg = nx.Graph([("b", "a"), ("c", "a")])
    assert edges_among(["c", "a", "b", "a"], kg) == {("a", "b"), ("a", "c")}


def test_labels_version_is_order_independent() -> None:
    assert labels_version({"x": "1", "y": "2"}) == labels_version({"y": "2", "x": "1"})
    assert labels_version({"x": "1"}) != labels_version({"x": "2"})


# ── AC-1: legacy output byte-identical ────────────────────────────────────────

#: SHA-256 (LF-normalised) of the legacy save_* outputs for the fixture below,
#: captured on private master BEFORE PR-019a. The new QuestionResult fields
#: must not change a single byte.
GOLDEN = {
    "a/EU-RegQA-20_results.json": "af79a9a11321ffc960e8a431e1258606ddce0b206ad4e380c0804da751d019ff",  # noqa: E501
    "a/EU-RegQA-20_table.tex": "09716e1e4268aa7f0ca949d4c1e979850b1c2c6cd621d5a92a689a9171a4192a",
    "b/multigov_results.json": "3642007fca011c5f7355d0bbb2799ad59a6b15eb0461400846868855d3206469",
    "b/multigov_table.tex": "946478f305832881a9ecc5d245b43b1a0df1db0b6d61e0d0888a28203a8f5e89",
}


def _qr(i: int, method: str, **dag: object) -> br.QuestionResult:
    return br.QuestionResult(
        question_id=f"q{i}",
        question=f"question {i}?",
        gold_answer="yes",
        predicted_answer="yes" if i % 2 else "no",
        exact_match=float(i % 2),
        f1=0.5 + i / 10,
        latency_ms=100.0 + i,
        cost_usd=0.001 * i,
        total_tokens=50 + i,
        convergence_rounds=2,
        active_nodes=3 + i,
        method=method,
        shacl_pass=i,
        governance_accuracy=0.25 * i,
        **dag,
    )


def _summary(method: str, dataset: str, **dag: object) -> br.BenchmarkSummary:
    return br.BenchmarkSummary(
        method=method,
        dataset=dataset,
        n_questions=3,
        avg_em=0.66,
        avg_f1=0.7,
        avg_latency_ms=102.0,
        avg_cost_usd=0.002,
        avg_tokens=52.0,
        avg_rounds=2.0,
        avg_nodes=5.0,
        total_cost_usd=0.006,
        total_latency_s=0.3,
        question_results=[_qr(i, method, **dag) for i in range(1, 4)],
    )


@pytest.mark.parametrize(
    "dag",
    [{}, {"active_node_ids": ["n1", "n2"], "reasoning_mode": "full", "retrieval": {"mrr": 1.0}}],
)
def test_legacy_outputs_are_byte_identical(tmp_path: pathlib.Path, dag: dict) -> None:  # AC-1
    br.save_results(
        {
            "graqle-full": _summary("graqle-full", "EU-RegQA-20", **dag),
            "single-agent": _summary("single-agent", "EU-RegQA-20", **dag),
        },
        tmp_path / "a",
        "EU-RegQA-20",
    )
    br.save_multigov_results(
        {"graqle-pcst": _summary("graqle-pcst", "MultiGov-30", **dag)}, tmp_path / "b"
    )
    got = {
        p.relative_to(tmp_path).as_posix(): hashlib.sha256(
            p.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for p in tmp_path.rglob("*")
        if p.is_file()
    }
    assert got == GOLDEN


def test_dag_fields_only_in_the_extended_record() -> None:
    qr = _qr(1, "graqle-full", active_node_ids=["n1"], reasoning_mode="full")
    assert "active_node_ids" not in qr.to_dict()
    assert qr.to_dag_dict()["active_node_ids"] == ["n1"]
    assert qr.to_dag_dict()["reasoning_mode"] == "full"


# ── AC-2: node ids come from ReasoningResult.active_nodes ─────────────────────


def test_run_one_carries_active_node_ids(monkeypatch: pytest.MonkeyPatch) -> None:  # AC-2
    from graqle.core.types import ReasoningResult

    result = ReasoningResult(
        query="q",
        answer="yes",
        confidence=0.9,
        rounds_completed=2,
        active_nodes=["n3", "n1", "n2"],
        message_trace=[],
        cost_usd=0.0,
        latency_ms=1.0,
        metadata={"active_nodes": ["decoy"]},
        reasoning_mode="keyword",
    )

    class FakeGraph:
        def set_default_backend(self, backend: object) -> None: ...

        async def areason(self, question: str, internal: bool = False) -> ReasoningResult:
            return result

    monkeypatch.setattr(
        br.Graqle, "from_networkx", classmethod(lambda cls, kg, config: FakeGraph())
    )
    runner = br.BenchmarkRunner.__new__(br.BenchmarkRunner)
    runner.backend = SimpleNamespace(cost_per_1k_tokens=0.0)
    runner._build_config = lambda strategy: None  # type: ignore[method-assign]
    qr = asyncio.run(
        runner._run_one(
            method="graqle-pcst",
            question_id="q",
            question="q?",
            gold_answer="yes",
            kg=nx.Graph(),
            context_text="",
        )
    )
    assert qr.active_node_ids == ["n3", "n1", "n2"]  # ranked order kept; metadata ignored
    assert len(qr.active_node_ids) == qr.active_nodes
    assert qr.reasoning_mode == "keyword"


# ── AC-21: no scoring constants in the harness package ────────────────────────


def test_harness_package_has_no_scoring_constants() -> None:
    pkg = ROOT / "graqle" / "benchmarks" / "dag"
    for path in pkg.rglob("*.py"):
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
            t.id
            for n in ast.walk(tree)
            if isinstance(n, ast.Assign)
            for t in n.targets
            if isinstance(t, ast.Name)
        }
        assert not [n for n in names if n.startswith("W_")], path
        floats = {
            n.value
            for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, float)
        }
        assert floats <= {0.0, 0.5, 0.95, 1.0, 2.0}, (path, floats)
