"""DAG-2026 pluggable retrieval arms (CR-019 §3.1, §4.2, §5.3, PR-019b).

Every arm answers through the SAME prompt template and backend
(:func:`_shared_answer`, reusing ``benchmark_runner._run_single_agent``) so
cross-arm comparisons satisfy Inv-F3 (identical answer model). ``prepare()``
runs the arm's one-time construction cost OUTSIDE the per-question loop
(Inv-F6); ``retrieve()``/``answer()`` run once per question.

Two in-tree arms wrap real engine components rather than re-implementing
retrieval: :class:`VectorOnlyArm` (``ChunkScorer.score`` -- never
``activate()``, which adds a regex fallback and a skill-aware boost that
would inflate recall in benchmark mode) and :class:`GraphFirstArm` /
:class:`HybridArm` (``Graqle.areason`` under the existing ``pcst`` activation
strategy). :class:`BM25Arm` is a stdlib-only Okapi BM25 lexical baseline.
:class:`DeterministicQueryArm` loads its Cypher templates from an external
file -- template bodies are TS-4, private, and never embedded here.
"""

from __future__ import annotations

# -- graqle:intelligence --
# module: graqle.benchmarks.dag.arms
# risk: LOW (impact radius: 0 existing callers -- CR-019d's runners.py consumes it)
# dependencies: math, time, json, pathlib, dataclasses, typing, collections.abc,
#   graqle.benchmarks.benchmark_runner.{_normalize_answer,_run_single_agent},
#   graqle.benchmarks.dag.run_config.RunConfig,
#   graqle.core.graph.Graqle, graqle.config.settings.GraqleConfig,
#   graqle.activation.chunk_scorer.ChunkScorer
# constraints: no scoring-weight or threshold literals (CR-019 AC-21); Cypher
#   template BODIES are TS-4 and must never be hardcoded in this module
# -- /graqle:intelligence --
import json
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import networkx as nx

from graqle.activation.chunk_scorer import ChunkScorer
from graqle.benchmarks.benchmark_runner import _normalize_answer, _run_single_agent
from graqle.benchmarks.dag.run_config import RunConfig
from graqle.config.settings import GraqleConfig
from graqle.core.graph import Graqle

__all__ = [
    "AnswerRecord",
    "Arm",
    "ArmError",
    "BM25Arm",
    "ConstructionRecord",
    "CypherTemplate",
    "DegradedRun",
    "DeterministicQueryArm",
    "Evidence",
    "GraphFirstArm",
    "HybridArm",
    "LEGACY_ARM_MAP",
    "LongContextArm",
    "Passage",
    "VectorOnlyArm",
    "load_templates",
]

#: The three legacy ``benchmark_runner`` method strings, mapped onto the new
#: arm ids so existing callers keep working (CR-019 §4.2).
LEGACY_ARM_MAP: dict[str, str] = {
    "single-agent": "long_context",
    "graqle-pcst": "graph_first",
    "graqle-full": "graph_full_legacy",
}


class ArmError(RuntimeError):
    """An arm was used incorrectly (e.g. ``retrieve`` before ``prepare``)."""


class DegradedRun(ArmError):
    """A graph-activating arm did not complete in ``reasoning_mode == "full"``.

    The caller must count this run and exclude it from headline rows (§5.3),
    never silently score it.
    """

    def __init__(self, reasoning_mode: str) -> None:
        super().__init__(f"degraded reasoning_mode={reasoning_mode!r}; excluded from headline rows")
        self.reasoning_mode = reasoning_mode


@dataclass(frozen=True)
class Passage:
    """One piece of retrieved evidence text (§4.2)."""

    source_node_id: str
    chunk_idx: int
    text: str
    score: float


@dataclass(frozen=True)
class Evidence:
    """What an arm retrieved for one question (§4.2).

    ``node_ids`` is the ranked, de-duplication-preserving node-id list scored
    against gold (:mod:`graqle.benchmarks.dag.metrics`); it is empty when the
    arm has no node identity to offer (``long_context``). ``applicable``
    distinguishes "retrieved nothing" from "this arm does not apply to this
    question" (:meth:`not_applicable`) -- the latter must be scored "n/a",
    never 0 (§5.3).
    """

    node_ids: tuple[str, ...]
    passages: tuple[Passage, ...]
    tokens: int
    construction_ms: float = 0.0
    applicable: bool = True

    @classmethod
    def empty(cls) -> Evidence:
        return cls(node_ids=(), passages=(), tokens=0)

    @classmethod
    def not_applicable(cls) -> Evidence:
        return cls(node_ids=(), passages=(), tokens=0, applicable=False)


@dataclass(frozen=True)
class ConstructionRecord:
    """One arm's one-time construction cost (Inv-F6, §4.2)."""

    arm_id: str
    ms: float
    embed_calls: int = 0


@dataclass(frozen=True)
class AnswerRecord:
    """The shared-template answer for one (question, arm) pair (§4.2)."""

    text: str
    tokens: int
    latency_ms: float


class Arm(Protocol):
    """Structural protocol every retrieval arm satisfies (§4.2).

    ``prepare`` builds the arm's index/graph once; ``retrieve``/``answer`` run
    per question. ``cypher_templates`` defaults to empty -- only
    :class:`DeterministicQueryArm` overrides it.

    Arm instances hold per-run state set by ``prepare``; the harness loop
    (§5.4) calls ``retrieve``/``answer`` for one question at a time on one
    instance, never concurrently -- arms are not safe to share across
    concurrent coroutines.
    """

    arm_id: str

    def prepare(self, corpus: Any, cfg: RunConfig) -> ConstructionRecord: ...

    async def retrieve(self, q: Any, budget_tokens: int) -> Evidence: ...

    async def answer(self, q: Any, ev: Evidence, backend: Any) -> AnswerRecord: ...

    def cypher_templates(self) -> tuple[str, ...]: ...


class _BaseArm:
    """Shared no-op default so concrete arms only override what they need."""

    def cypher_templates(self) -> tuple[str, ...]:
        return ()


# ── shared helpers ────────────────────────────────────────────────────────────


def _tokenize(text: str) -> list[str]:
    return _normalize_answer(text).split()


def _count_tokens(text: str) -> int:
    """Whitespace token estimate (matches ``benchmark_runner._run_single_agent``)."""
    return len(text.split())


def _node_text(graph: Any, node_id: str) -> str:
    """Best-effort text for a KG node: its ``description``, falling back to ``label``."""
    if node_id not in graph.nodes:
        return ""
    data = graph.nodes[node_id]
    return str(data.get("description") or data.get("label") or "")


def _passages_for(ranked: Sequence[str], graph: Any, budget_tokens: int) -> tuple[Passage, ...]:
    """One passage per ranked node (its full node text) until the budget is spent."""
    passages: list[Passage] = []
    used = 0
    for node_id in ranked:
        text = _node_text(graph, node_id)
        if not text:
            continue
        tokens = _count_tokens(text)
        if passages and used + tokens > budget_tokens:
            break
        passages.append(Passage(source_node_id=node_id, chunk_idx=0, text=text, score=1.0))
        used += tokens
        if used >= budget_tokens:
            break
    return tuple(passages)


async def _shared_answer(q: Any, ev: Evidence, backend: Any, max_tokens: int) -> AnswerRecord:
    """The one answer prompt template every arm shares (Inv-F3)."""
    context = "\n\n".join(p.text for p in ev.passages)
    text, latency_ms, tokens = await _run_single_agent(backend, q.text, context, max_tokens=max_tokens)
    return AnswerRecord(text=text, tokens=tokens, latency_ms=latency_ms)


# ── BM25 (lexical baseline) ────────────────────────────────────────────────────


class _BM25Index:
    """Okapi BM25 over node text, stdlib only (~40 lines, no new dependency).

    ``k1``/``b`` are the caller's explicit choice -- this module carries no
    tuned default (AC-21); the harness settings own the real values.
    """

    def __init__(self, documents: Sequence[tuple[str, str]], *, k1: float, b: float) -> None:
        self._k1 = k1
        self._b = b
        self._ids = [doc_id for doc_id, _ in documents]
        doc_tokens = [_tokenize(text) for _, text in documents]
        self._doc_tokens = doc_tokens
        self._doc_len = [len(toks) for toks in doc_tokens]
        self._avg_len = sum(self._doc_len) / len(self._doc_len) if self._doc_len else 0.0
        df: dict[str, int] = {}
        for toks in doc_tokens:
            for term in set(toks):
                df[term] = df.get(term, 0) + 1
        self._df = df
        self._n = len(doc_tokens)

    def _idf(self, term: str) -> float:
        df = self._df.get(term, 0)
        return math.log((self._n - df + 0.5) / (df + 0.5) + 1.0)

    def rank(self, query: str) -> list[str]:
        q_terms = _tokenize(query)
        scored: list[tuple[str, float]] = []
        for idx, toks in enumerate(self._doc_tokens):
            doc_len = self._doc_len[idx]
            if doc_len == 0 or self._avg_len == 0.0:
                scored.append((self._ids[idx], 0.0))
                continue
            counts: dict[str, int] = {}
            for term in toks:
                counts[term] = counts.get(term, 0) + 1
            score = 0.0
            for term in q_terms:
                tf = counts.get(term, 0)
                if tf == 0:
                    continue
                idf = self._idf(term)
                denom = tf + self._k1 * (1 - self._b + self._b * doc_len / self._avg_len)
                score += idf * (tf * (self._k1 + 1)) / denom
            scored.append((self._ids[idx], score))
        scored.sort(key=lambda kv: kv[1], reverse=True)
        return [doc_id for doc_id, _ in scored]


class BM25Arm(_BaseArm):
    """Lexical baseline over node text (§5.3)."""

    arm_id = "bm25"

    def __init__(self, *, k1: float, b: float) -> None:
        self._k1 = k1
        self._b = b
        self._index: _BM25Index | None = None
        self._graph: nx.Graph | None = None
        self._cfg: RunConfig | None = None

    def prepare(self, corpus: Any, cfg: RunConfig) -> ConstructionRecord:
        t0 = time.perf_counter()
        self._cfg = cfg
        self._graph = corpus.graph
        documents = [(node_id, _node_text(corpus.graph, node_id)) for node_id in corpus.graph.nodes]
        self._index = _BM25Index(documents, k1=self._k1, b=self._b)
        return ConstructionRecord(arm_id=self.arm_id, ms=(time.perf_counter() - t0) * 1000)

    async def retrieve(self, q: Any, budget_tokens: int) -> Evidence:
        if self._index is None or self._graph is None:
            raise ArmError(f"{self.arm_id}.retrieve called before prepare()")
        ranked = self._index.rank(q.text)
        passages = _passages_for(ranked, self._graph, budget_tokens)
        return Evidence(
            node_ids=tuple(p.source_node_id for p in passages),
            passages=passages,
            tokens=sum(_count_tokens(p.text) for p in passages),
        )

    async def answer(self, q: Any, ev: Evidence, backend: Any) -> AnswerRecord:
        if self._cfg is None:
            raise ArmError(f"{self.arm_id}.answer called before prepare()")
        return await _shared_answer(q, ev, backend, self._cfg.answer_max_tokens)


# ── long-context (no ranking) ──────────────────────────────────────────────────


class LongContextArm(_BaseArm):
    """Raw documents in corpus order, truncated to budget -- no retrieval ranking (§5.3)."""

    arm_id = "long_context"

    def __init__(self) -> None:
        self._cfg: RunConfig | None = None
        self._corpus: Any = None

    def prepare(self, corpus: Any, cfg: RunConfig) -> ConstructionRecord:
        self._cfg = cfg
        self._corpus = corpus
        return ConstructionRecord(arm_id=self.arm_id, ms=0.0)

    async def retrieve(self, q: Any, budget_tokens: int) -> Evidence:
        if self._corpus is None:
            raise ArmError(f"{self.arm_id}.retrieve called before prepare()")
        passages: list[Passage] = []
        used = 0
        for text in self._corpus.documents_in_order():
            tokens = _count_tokens(text)
            if passages and used + tokens > budget_tokens:
                break
            passages.append(
                Passage(source_node_id=f"doc{len(passages)}", chunk_idx=len(passages), text=text, score=1.0)
            )
            used += tokens
            if used >= budget_tokens:
                break
        return Evidence(node_ids=(), passages=tuple(passages), tokens=used)

    async def answer(self, q: Any, ev: Evidence, backend: Any) -> AnswerRecord:
        if self._cfg is None:
            raise ArmError(f"{self.arm_id}.answer called before prepare()")
        return await _shared_answer(q, ev, backend, self._cfg.answer_max_tokens)


# ── vector-only (chunk-embedding similarity) ───────────────────────────────────


class VectorOnlyArm(_BaseArm):
    """Chunk-embedding similarity ranking over the in-memory KG (§5.3).

    Wraps the corpus's networkx graph into a :class:`Graqle` once (``prepare``)
    and calls :meth:`ChunkScorer.score` only -- never ``activate()``, which
    mixes in a regex fallback and a skill-aware boost that would inflate
    recall in benchmark mode.
    """

    arm_id = "vector_only"

    def __init__(self, *, max_nodes: int, min_score: float = 0.0) -> None:
        self._max_nodes = max_nodes
        self._min_score = min_score
        self._scorer: ChunkScorer | None = None
        self._graqle: Graqle | None = None
        self._raw_graph: nx.Graph | None = None
        self._cfg: RunConfig | None = None

    def prepare(self, corpus: Any, cfg: RunConfig) -> ConstructionRecord:
        t0 = time.perf_counter()
        self._cfg = cfg
        self._raw_graph = corpus.graph
        self._graqle = Graqle.from_networkx(corpus.graph, config=GraqleConfig.default())
        self._scorer = ChunkScorer(max_nodes=self._max_nodes, min_score=self._min_score)
        return ConstructionRecord(arm_id=self.arm_id, ms=(time.perf_counter() - t0) * 1000)

    async def retrieve(self, q: Any, budget_tokens: int) -> Evidence:
        if self._scorer is None or self._graqle is None:
            raise ArmError(f"{self.arm_id}.retrieve called before prepare()")
        scores = self._scorer.score(self._graqle, q.text)
        ranked = [nid for nid, _ in sorted(scores.items(), key=lambda kv: kv[1], reverse=True)]
        passages = _passages_for(ranked, self._raw_graph, budget_tokens)
        return Evidence(
            node_ids=tuple(p.source_node_id for p in passages),
            passages=passages,
            tokens=sum(_count_tokens(p.text) for p in passages),
        )

    async def answer(self, q: Any, ev: Evidence, backend: Any) -> AnswerRecord:
        if self._cfg is None:
            raise ArmError(f"{self.arm_id}.answer called before prepare()")
        return await _shared_answer(q, ev, backend, self._cfg.answer_max_tokens)


# ── graph-first (existing PCST path) and hybrid ────────────────────────────────


class GraphFirstArm(_BaseArm):
    """PCST-activated graph-first retrieval: the existing ``graqle-pcst`` path (§5.3).

    ``activate_only`` raises :class:`DegradedRun` when ``reasoning_mode !=
    "full"`` -- the caller must exclude the run from headline rows and count
    it, never score it. To satisfy Inv-F3, ``answer`` is the SHARED template
    fed the PCST-activated evidence, not the pipeline's own ``areason``
    answer text (the two are reported separately; only the shared-template
    answer enters cross-arm comparisons).
    """

    arm_id = "graph_first"

    def __init__(self, *, max_nodes: int) -> None:
        self._max_nodes = max_nodes
        self._graph: Graqle | None = None
        self._raw_graph: nx.Graph | None = None
        self._cfg: RunConfig | None = None

    def prepare(self, corpus: Any, cfg: RunConfig) -> ConstructionRecord:
        t0 = time.perf_counter()
        self._cfg = cfg
        self._raw_graph = corpus.graph
        config = GraqleConfig.default()
        config.activation.strategy = "pcst"
        config.activation.max_nodes = self._max_nodes
        self._graph = Graqle.from_networkx(corpus.graph, config=config)
        return ConstructionRecord(arm_id=self.arm_id, ms=(time.perf_counter() - t0) * 1000)

    async def activate_only(self, q: Any) -> list[str]:
        if self._graph is None:
            raise ArmError(f"{self.arm_id}.retrieve called before prepare()")
        result = await self._graph.areason(q.text, internal=True)
        if result.reasoning_mode != "full":
            raise DegradedRun(result.reasoning_mode)
        return list(result.active_nodes)

    async def retrieve(self, q: Any, budget_tokens: int) -> Evidence:
        ranked = await self.activate_only(q)
        passages = _passages_for(ranked, self._raw_graph, budget_tokens)
        return Evidence(
            node_ids=tuple(ranked),
            passages=passages,
            tokens=sum(_count_tokens(p.text) for p in passages),
        )

    async def answer(self, q: Any, ev: Evidence, backend: Any) -> AnswerRecord:
        if self._cfg is None:
            raise ArmError(f"{self.arm_id}.answer called before prepare()")
        return await _shared_answer(q, ev, backend, self._cfg.answer_max_tokens)


class HybridArm(_BaseArm):
    """Graph selects node structure; passages preserved from the KG, no PCST answer call (§5.3)."""

    arm_id = "hybrid"

    def __init__(self, *, max_nodes: int) -> None:
        self._graph_first = GraphFirstArm(max_nodes=max_nodes)
        self._raw_graph: nx.Graph | None = None
        self._cfg: RunConfig | None = None

    def prepare(self, corpus: Any, cfg: RunConfig) -> ConstructionRecord:
        self._cfg = cfg
        self._raw_graph = corpus.graph
        record = self._graph_first.prepare(corpus, cfg)
        return ConstructionRecord(arm_id=self.arm_id, ms=record.ms)

    async def retrieve(self, q: Any, budget_tokens: int) -> Evidence:
        if self._raw_graph is None:
            raise ArmError(f"{self.arm_id}.retrieve called before prepare()")
        ranked = await self._graph_first.activate_only(q)
        passages = _passages_for(ranked, self._raw_graph, budget_tokens)
        return Evidence(
            node_ids=tuple(ranked),
            passages=passages,
            tokens=sum(_count_tokens(p.text) for p in passages),
        )

    async def answer(self, q: Any, ev: Evidence, backend: Any) -> AnswerRecord:
        if self._cfg is None:
            raise ArmError(f"{self.arm_id}.answer called before prepare()")
        return await _shared_answer(q, ev, backend, self._cfg.answer_max_tokens)


# ── deterministic query (rule/query engine) ────────────────────────────────────


@dataclass(frozen=True)
class CypherTemplate:
    """One deterministic-query template record (§5.3).

    Template *bodies* are TS-4: private, loaded from an
    external file at run time, and never hardcoded in this module.
    """

    id: str
    category: str
    cypher: str
    params_schema: tuple[str, ...] = ()
    answer_shape: str = ""


def load_templates(path: str) -> tuple[CypherTemplate, ...]:
    """Load deterministic-query templates from an external JSON file (TS-4)."""
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    return tuple(
        CypherTemplate(
            id=row["id"],
            category=row["category"],
            cypher=row["cypher"],
            params_schema=tuple(row.get("params_schema", ())),
            answer_shape=row.get("answer_shape", ""),
        )
        for row in rows
    )


class _TemplateRouter:
    """Exact-match routing on the question's ``template_id``/``category`` -- NO LLM routing (§5.3)."""

    def __init__(self, templates: Sequence[CypherTemplate]) -> None:
        self._by_id = {t.id: t for t in templates}
        by_category: dict[str, list[CypherTemplate]] = {}
        for t in templates:
            by_category.setdefault(t.category, []).append(t)
        self._by_category = by_category

    def match(self, q: Any) -> CypherTemplate | None:
        template_id = getattr(q, "template_id", None)
        if template_id is not None:
            return self._by_id.get(template_id)
        category = getattr(q, "category", None)
        if category is None:
            return None
        candidates = self._by_category.get(category, [])
        return candidates[0] if len(candidates) == 1 else None


class DeterministicQueryArm(_BaseArm):
    """Rule/query-engine control for governed structured questions (§5.3).

    A question with no matching template is :meth:`Evidence.not_applicable`
    -- scored "n/a", never a recall-0 miss (coverage limit reported
    separately, charter §9).
    """

    arm_id = "deterministic_query"

    def __init__(self, *, templates_path: str) -> None:
        self._templates_path = templates_path
        self._templates: tuple[CypherTemplate, ...] = ()
        self._router: _TemplateRouter | None = None
        self._corpus: Any = None
        self._cfg: RunConfig | None = None

    def prepare(self, corpus: Any, cfg: RunConfig) -> ConstructionRecord:
        t0 = time.perf_counter()
        self._cfg = cfg
        self._corpus = corpus
        self._templates = load_templates(self._templates_path)
        self._router = _TemplateRouter(self._templates)
        return ConstructionRecord(arm_id=self.arm_id, ms=(time.perf_counter() - t0) * 1000)

    def cypher_templates(self) -> tuple[str, ...]:
        return tuple(t.id for t in self._templates)

    async def retrieve(self, q: Any, budget_tokens: int) -> Evidence:
        if self._router is None or self._corpus is None:
            raise ArmError(f"{self.arm_id}.retrieve called before prepare()")
        template = self._router.match(q)
        if template is None:
            return Evidence.not_applicable()
        params = dict(getattr(q, "params", {}) or {})
        rows = self._corpus.connector.run_read(template.cypher, **params)
        node_ids: list[str] = []
        passages: list[Passage] = []
        used = 0
        for row in rows:
            node_id = row["node_id"]
            text = str(row.get("text", "") or "")
            tokens = _count_tokens(text)
            if passages and used + tokens > budget_tokens:
                break
            node_ids.append(node_id)
            passages.append(Passage(source_node_id=node_id, chunk_idx=0, text=text, score=1.0))
            used += tokens
            if used >= budget_tokens:
                break
        return Evidence(node_ids=tuple(node_ids), passages=tuple(passages), tokens=used)

    async def answer(self, q: Any, ev: Evidence, backend: Any) -> AnswerRecord:
        if self._cfg is None:
            raise ArmError(f"{self.arm_id}.answer called before prepare()")
        if not ev.applicable:
            return AnswerRecord(text="", tokens=0, latency_ms=0.0)
        return await _shared_answer(q, ev, backend, self._cfg.answer_max_tokens)
