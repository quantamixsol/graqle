"""DAG-2026 retrieval metrics over gold node ids (CR-019 §2.1, PR-019a).

``ranked`` is the activated node-id list in activation order, taken from
``ReasoningResult.active_nodes`` (carried on ``QuestionResult.active_node_ids``),
never from ``metadata``.

Fail-closed conventions:

* An EMPTY gold set raises: the question must be excluded from the family, not
  scored 0 (AC-4). Every gold-based metric shares this rule.
* ``path_completeness`` is NaN for single-hop questions (no gold path); NaN
  values are excluded from family means by :func:`family_mean` (AC-3).
* The support threshold ``tau`` for unsupported claims is a REQUIRED argument.
  Its value is private tuning, so this module has no default.
"""

from __future__ import annotations

# -- graqle:intelligence --
# module: graqle.benchmarks.dag.metrics
# risk: LOW (impact radius: 0 existing callers -- CR-019b/d consume it)
# dependencies: math, re, dataclasses, networkx (typing only),
#   graqle.benchmarks.benchmark_runner._normalize_answer
# constraints: no scoring-weight or threshold literals (CR-019 AC-21)
# -- /graqle:intelligence --
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from graqle.benchmarks.benchmark_runner import _normalize_answer

__all__ = [
    "RetrievalScores",
    "evidence_precision",
    "family_mean",
    "mrr",
    "ndcg_at_k",
    "path_completeness",
    "percentiles",
    "precision_at_k",
    "recall_at_k",
    "score_question",
    "unsupported_claim_rate",
]


def _require_gold(gold: set[str]) -> None:
    if not gold:
        raise ValueError("empty gold set: the question must be excluded, not scored 0")


def _require_k(k: int) -> None:
    if k < 1:
        raise ValueError("k must be >= 1")


def recall_at_k(gold: set[str], ranked: Sequence[str], k: int) -> float:
    """|gold ∩ ranked[:k]| / |gold|."""
    _require_gold(gold)
    _require_k(k)
    return len(gold & set(ranked[:k])) / len(gold)


def precision_at_k(gold: set[str], ranked: Sequence[str], k: int) -> float:
    """|gold ∩ ranked[:k]| / k (the denominator is k even when fewer were retrieved)."""
    _require_gold(gold)
    _require_k(k)
    return len(gold & set(ranked[:k])) / k


def mrr(gold: set[str], ranked: Sequence[str]) -> float:
    """1 / rank of the first gold node; 0 when none was retrieved."""
    _require_gold(gold)
    for i, v in enumerate(ranked, 1):
        if v in gold:
            return 1.0 / i
    return 0.0


def ndcg_at_k(gold: set[str], ranked: Sequence[str], k: int) -> float:
    """Binary-relevance nDCG@k. A node repeated in ``ranked`` earns credit once."""
    _require_gold(gold)
    _require_k(k)
    seen: set[str] = set()
    dcg = 0.0
    for i, v in enumerate(ranked[:k], 1):
        if v in gold and v not in seen:
            dcg += 1.0 / math.log2(i + 1)
        seen.add(v)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(gold), k) + 1))
    return dcg / idcg


def evidence_precision(gold: set[str], ranked: Sequence[str]) -> float:
    """Share of retrieved nodes that are gold; NaN when nothing was retrieved."""
    _require_gold(gold)
    distinct = set(ranked)
    if not distinct:
        return float("nan")
    return len(gold & distinct) / len(distinct)


def path_completeness(gold_edges: set[tuple[str, str]], ranked: Sequence[str], kg: Any) -> float:
    """Share of gold path edges whose endpoints were both activated and which exist in ``kg``.

    NaN for single-hop questions (no gold path): undefined, not zero.
    """
    if not gold_edges:
        return float("nan")
    active = set(ranked)
    present = {(u, v) for (u, v) in gold_edges if u in active and v in active and kg.has_edge(u, v)}
    return len(present) / len(gold_edges)


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _split_sentences(text: str) -> list[str]:
    return [s for s in (p.strip() for p in _SENTENCE_END.split(text.strip())) if s]


def _coverage(sentence_tokens: list[str], passage_tokens: set[str]) -> float:
    """Share of a sentence's distinct tokens that occur in the passage."""
    distinct = set(sentence_tokens)
    return len(distinct & passage_tokens) / len(distinct) if distinct else 0.0


def unsupported_claim_rate(
    answer: str, passages: Iterable[str], key_entities: Iterable[str], *, tau: float
) -> float:
    """Share of answer sentences supported by NO passage and naming NO key entity.

    A sentence is supported when its token coverage in some passage is at
    least ``tau``, or it names a key entity. ``tau`` is private tuning with no
    default. An empty answer makes no claims and scores 0.
    """
    if not 0.0 < tau <= 1.0:
        raise ValueError("tau must be in (0, 1]")
    sentences = _split_sentences(answer)
    if not sentences:
        return 0.0
    passage_tokens = [set(_normalize_answer(p).split()) for p in passages]
    entities = [e.lower() for e in key_entities if e]

    def supported(sentence: str) -> bool:
        tokens = _normalize_answer(sentence).split()
        if any(_coverage(tokens, pt) >= tau for pt in passage_tokens):
            return True
        low = sentence.lower()
        return any(e in low for e in entities)

    return sum(1 for s in sentences if not supported(s)) / len(sentences)


def _percentile(sorted_xs: Sequence[float], q: float) -> float:
    """Linear-interpolation percentile (numpy's default method)."""
    if not sorted_xs:
        return float("nan")
    pos = (len(sorted_xs) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * (pos - lo)


def percentiles(xs: Iterable[float]) -> dict[str, float]:
    """P50, P95 and max; NaN for all three when ``xs`` is empty."""
    ordered = sorted(xs)
    return {
        "p50": _percentile(ordered, 0.50),
        "p95": _percentile(ordered, 0.95),
        "max": ordered[-1] if ordered else float("nan"),
    }


def family_mean(values: Iterable[float]) -> float:
    """Mean over defined values; NaN (undefined) entries are excluded, not counted as 0."""
    defined = [v for v in values if not math.isnan(v)]
    return sum(defined) / len(defined) if defined else float("nan")


@dataclass(frozen=True)
class RetrievalScores:
    recall_at_k: dict[int, float]
    precision_at_k: dict[int, float]
    ndcg_at_k: dict[int, float]
    mrr: float
    evidence_precision: float
    path_completeness: float
    n_gold: int
    n_retrieved: int
    extra: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "recall_at_k": {str(k): v for k, v in self.recall_at_k.items()},
            "precision_at_k": {str(k): v for k, v in self.precision_at_k.items()},
            "ndcg_at_k": {str(k): v for k, v in self.ndcg_at_k.items()},
            "mrr": self.mrr,
            "evidence_precision": self.evidence_precision,
            "path_completeness": self.path_completeness,
            "n_gold": self.n_gold,
            "n_retrieved": self.n_retrieved,
            **self.extra,
        }


def score_question(
    gold: set[str],
    ranked: Sequence[str],
    ks: Sequence[int],
    *,
    gold_edges: set[tuple[str, str]] | None = None,
    kg: Any = None,
) -> RetrievalScores:
    """All §2.1 retrieval metrics for one question. Raises on an empty gold set."""
    _require_gold(gold)
    if not ks:
        raise ValueError("at least one k is required")
    edges = gold_edges or set()
    if edges and kg is None:
        raise ValueError("path completeness needs the KG when gold edges are given")
    return RetrievalScores(
        recall_at_k={k: recall_at_k(gold, ranked, k) for k in ks},
        precision_at_k={k: precision_at_k(gold, ranked, k) for k in ks},
        ndcg_at_k={k: ndcg_at_k(gold, ranked, k) for k in ks},
        mrr=mrr(gold, ranked),
        evidence_precision=evidence_precision(gold, ranked),
        path_completeness=path_completeness(edges, ranked, kg) if edges else float("nan"),
        n_gold=len(gold),
        n_retrieved=len(set(ranked)),
    )
