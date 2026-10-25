"""CR-019 PR-019b -- Arm protocol and concrete arms (§4.2, §5.3)."""

from __future__ import annotations

import asyncio
import json
import pathlib
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import patch

import networkx as nx
import pytest

from graqle.activation.chunk_scorer import ChunkScorer
from graqle.benchmarks.dag import arms as arms_mod
from graqle.benchmarks.dag.arms import (
    ArmError,
    BM25Arm,
    DegradedRun,
    DeterministicQueryArm,
    Evidence,
    GraphFirstArm,
    HybridArm,
    LEGACY_ARM_MAP,
    LongContextArm,
    Passage,
    VectorOnlyArm,
    load_templates,
)
from graqle.benchmarks.dag.run_config import RunConfig


def _cfg(**overrides: object) -> RunConfig:
    base = dict(
        experiment="E1",
        arms=("bm25",),
        corpus_sha256="s",
        question_set_sha256="q",
        labels_version="l",
        answer_model_id="fake",
        answer_temperature=0.0,
        answer_max_tokens=64,
        evidence_budget_tokens=512,
        sampling_seed=1,
        sdk_version="0.84.0",
    )
    base.update(overrides)
    return RunConfig(**base)


@dataclass
class _FakeCorpus:
    graph: nx.Graph
    _docs: list[str] = field(default_factory=list)
    connector: object | None = None

    def documents_in_order(self) -> list[str]:
        return self._docs


class _FakeBackend:
    """Duck-types ``benchmark_runner._run_single_agent``'s backend argument."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    async def generate(self, prompt: str, max_tokens: int = 256) -> str:
        self.calls.append((prompt, max_tokens))
        return "fake answer"


def _kg() -> nx.Graph:
    g = nx.Graph()
    g.add_node("giraffe", label="Giraffe", description="Giraffes are tall herbivores with long necks.")
    g.add_node("submarine", label="Submarine", description="Submarines are underwater naval vessels.")
    return g


# ── LEGACY_ARM_MAP ─────────────────────────────────────────────────────────────


def test_legacy_arm_map_covers_the_three_benchmark_runner_methods() -> None:
    assert LEGACY_ARM_MAP == {
        "single-agent": "long_context",
        "graqle-pcst": "graph_first",
        "graqle-full": "graph_full_legacy",
    }


# ── BM25Arm ────────────────────────────────────────────────────────────────────


def test_bm25_ranks_the_lexically_matching_node_first() -> None:
    arm = BM25Arm(k1=1.5, b=0.75)
    corpus = _FakeCorpus(graph=_kg())
    arm.prepare(corpus, _cfg(arms=("bm25",)))
    ev = asyncio.run(arm.retrieve(SimpleNamespace(text="Which animal has a long neck?"), budget_tokens=1000))
    assert ev.node_ids[0] == "giraffe"


def test_bm25_retrieve_before_prepare_fails_closed() -> None:
    arm = BM25Arm(k1=1.5, b=0.75)
    with pytest.raises(ArmError):
        asyncio.run(arm.retrieve(SimpleNamespace(text="x"), budget_tokens=10))


def test_bm25_answer_uses_shared_template_and_cfg_max_tokens() -> None:
    arm = BM25Arm(k1=1.5, b=0.75)
    corpus = _FakeCorpus(graph=_kg())
    arm.prepare(corpus, _cfg(answer_max_tokens=99))
    ev = asyncio.run(arm.retrieve(SimpleNamespace(text="submarine"), budget_tokens=1000))
    backend = _FakeBackend()
    record = asyncio.run(arm.answer(SimpleNamespace(text="submarine"), ev, backend))
    assert record.text == "fake answer"
    assert backend.calls[0][1] == 99


def test_bm25_construction_cost_is_recorded_once_and_excluded_from_per_question_evidence() -> None:  # AC-8
    arm = BM25Arm(k1=1.5, b=0.75)
    corpus = _FakeCorpus(graph=_kg())
    record = arm.prepare(corpus, _cfg())
    assert record.arm_id == "bm25"
    assert record.ms >= 0.0
    ev = asyncio.run(arm.retrieve(SimpleNamespace(text="giraffe"), budget_tokens=1000))
    assert ev.construction_ms == 0.0  # per-question Evidence never carries the one-time construction cost


def test_bm25_respects_the_evidence_budget() -> None:
    arm = BM25Arm(k1=1.5, b=0.75)
    corpus = _FakeCorpus(graph=_kg())
    arm.prepare(corpus, _cfg())
    tiny = asyncio.run(arm.retrieve(SimpleNamespace(text="giraffe submarine"), budget_tokens=1))
    assert len(tiny.passages) == 1
    full = asyncio.run(arm.retrieve(SimpleNamespace(text="giraffe submarine"), budget_tokens=1000))
    assert len(full.passages) == 2


# ── LongContextArm ─────────────────────────────────────────────────────────────


def test_long_context_has_no_node_identity_and_truncates_to_budget() -> None:
    arm = LongContextArm()
    corpus = _FakeCorpus(graph=nx.Graph(), _docs=["one two three four", "five six seven eight"])
    arm.prepare(corpus, _cfg())
    full = asyncio.run(arm.retrieve(SimpleNamespace(text="q"), budget_tokens=1000))
    assert full.node_ids == ()
    assert len(full.passages) == 2
    truncated = asyncio.run(arm.retrieve(SimpleNamespace(text="q"), budget_tokens=4))
    assert len(truncated.passages) == 1
    assert truncated.passages[0].text == "one two three four"


# ── VectorOnlyArm (real ChunkScorer, cache disabled) ───────────────────────────


@pytest.fixture
def no_chunk_cache():
    with patch.object(ChunkScorer, "_load_cache", return_value=False):
        yield


def test_vector_only_calls_score_not_activate(no_chunk_cache) -> None:
    arm = VectorOnlyArm(max_nodes=5, min_score=0.0)
    corpus = _FakeCorpus(graph=_kg())
    arm.prepare(corpus, _cfg(arms=("vector_only",)))
    with patch.object(ChunkScorer, "activate") as activate_mock:
        ev = asyncio.run(arm.retrieve(SimpleNamespace(text="Which animal has a long neck?"), budget_tokens=1000))
    activate_mock.assert_not_called()
    assert set(ev.node_ids) <= {"giraffe", "submarine"}


def test_vector_only_retrieve_before_prepare_fails_closed() -> None:
    arm = VectorOnlyArm(max_nodes=5)
    with pytest.raises(ArmError):
        asyncio.run(arm.retrieve(SimpleNamespace(text="x"), budget_tokens=10))


# ── GraphFirstArm / HybridArm (engine boundary faked, as in test_dag_gold_and_runner.py) ──


class _FakeReasonGraph:
    def __init__(self, result: object) -> None:
        self._result = result

    async def areason(self, query: str, internal: bool = False):
        return self._result


def _patch_from_networkx(monkeypatch: pytest.MonkeyPatch, graph: object) -> None:
    monkeypatch.setattr(arms_mod.Graqle, "from_networkx", classmethod(lambda cls, kg, config=None: graph))


def test_graph_first_returns_ranked_active_nodes_on_full_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    result = SimpleNamespace(active_nodes=["n3", "n1"], reasoning_mode="full")
    _patch_from_networkx(monkeypatch, _FakeReasonGraph(result))
    arm = GraphFirstArm(max_nodes=5)
    corpus = _FakeCorpus(graph=_kg())
    arm.prepare(corpus, _cfg(arms=("graph_first",)))
    ev = asyncio.run(arm.retrieve(SimpleNamespace(text="q"), budget_tokens=1000))
    assert ev.node_ids == ("n3", "n1")  # ranked order kept, not alphabetised


def test_graph_first_raises_degraded_run_on_non_full_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    result = SimpleNamespace(active_nodes=["n1"], reasoning_mode="keyword")
    _patch_from_networkx(monkeypatch, _FakeReasonGraph(result))
    arm = GraphFirstArm(max_nodes=5)
    corpus = _FakeCorpus(graph=_kg())
    arm.prepare(corpus, _cfg(arms=("graph_first",)))
    with pytest.raises(DegradedRun) as err:
        asyncio.run(arm.retrieve(SimpleNamespace(text="q"), budget_tokens=1000))
    assert err.value.reasoning_mode == "keyword"


def test_hybrid_shares_graph_first_activation_without_answering(monkeypatch: pytest.MonkeyPatch) -> None:
    result = SimpleNamespace(active_nodes=["giraffe"], reasoning_mode="full")
    _patch_from_networkx(monkeypatch, _FakeReasonGraph(result))
    arm = HybridArm(max_nodes=5)
    corpus = _FakeCorpus(graph=_kg())
    arm.prepare(corpus, _cfg(arms=("hybrid",)))
    ev = asyncio.run(arm.retrieve(SimpleNamespace(text="q"), budget_tokens=1000))
    assert ev.node_ids == ("giraffe",)
    assert ev.passages[0].text.startswith("Giraffes")


# ── DeterministicQueryArm ──────────────────────────────────────────────────────


class _FakeConnector:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows
        self.calls: list[tuple[str, dict]] = []

    def run_read(self, cypher: str, **params: object) -> list[dict]:
        self.calls.append((cypher, params))
        return self._rows


def _write_templates(tmp_path: pathlib.Path) -> str:
    path = tmp_path / "templates.json"
    path.write_text(
        json.dumps(
            [
                {
                    "id": "tpl-1",
                    "category": "governance_scope",
                    "cypher": "MATCH (n) RETURN n.id AS node_id, n.text AS text",
                    "params_schema": ["policy_id"],
                    "answer_shape": "list",
                }
            ]
        ),
        encoding="utf-8",
    )
    return str(path)


def test_deterministic_query_matches_by_template_id_and_runs_cypher(tmp_path: pathlib.Path) -> None:
    connector = _FakeConnector(rows=[{"node_id": "n1", "text": "policy text"}])
    corpus = _FakeCorpus(graph=nx.Graph(), connector=connector)
    arm = DeterministicQueryArm(templates_path=_write_templates(tmp_path))
    arm.prepare(corpus, _cfg(arms=("deterministic_query",)))
    assert arm.cypher_templates() == ("tpl-1",)
    q = SimpleNamespace(text="q", template_id="tpl-1", params={"policy_id": "p1"})
    ev = asyncio.run(arm.retrieve(q, budget_tokens=1000))
    assert ev.applicable
    assert ev.node_ids == ("n1",)
    assert connector.calls[0][1] == {"policy_id": "p1"}


def test_deterministic_query_scores_no_match_as_not_applicable_not_zero(tmp_path: pathlib.Path) -> None:
    connector = _FakeConnector(rows=[])
    corpus = _FakeCorpus(graph=nx.Graph(), connector=connector)
    arm = DeterministicQueryArm(templates_path=_write_templates(tmp_path))
    arm.prepare(corpus, _cfg(arms=("deterministic_query",)))
    q = SimpleNamespace(text="q", template_id="no-such-template", params={})
    ev = asyncio.run(arm.retrieve(q, budget_tokens=1000))
    assert ev.applicable is False
    assert ev.node_ids == ()
    assert not connector.calls  # no cypher executed for an inapplicable question
    record = asyncio.run(arm.answer(q, ev, backend=_FakeBackend()))
    assert record.text == ""


def test_load_templates_reads_the_external_file(tmp_path: pathlib.Path) -> None:
    templates = load_templates(_write_templates(tmp_path))
    assert templates[0].id == "tpl-1"
    assert templates[0].params_schema == ("policy_id",)


# ── Evidence ───────────────────────────────────────────────────────────────────


def test_evidence_not_applicable_is_distinct_from_empty() -> None:
    assert Evidence.not_applicable().applicable is False
    assert Evidence.empty().applicable is True
    assert Evidence.empty().node_ids == Evidence.not_applicable().node_ids == ()


def test_passage_is_a_plain_frozen_record() -> None:
    p = Passage(source_node_id="n1", chunk_idx=0, text="t", score=1.0)
    with pytest.raises(Exception):
        p.text = "other"  # frozen dataclass
