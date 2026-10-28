"""DAG-2026 gold labels: which KG nodes (and path edges) answer each question (CR-019 §5.2).

``labels_version`` identifies the label set and is recorded in every run
(fairness invariant Inv-F5). For EU-RegQA the article→node mapping is a
private, versioned artefact. This module only consumes it; its SHA-256 is the
public ``labels_version``.
"""

from __future__ import annotations

# -- graqle:intelligence --
# module: graqle.benchmarks.dag.gold
# risk: LOW (impact radius: 0 existing callers)
# dependencies: hashlib, json, networkx (typing), graqle.benchmarks.{hotpotqa_loader,
#   multi_governance_benchmark, multi_governance_kg}
# constraints: unmapped articles EXCLUDE the question (fail closed), never score 0
# -- /graqle:intelligence --
import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "GoldLabels",
    "LabelError",
    "edges_among",
    "gold_from_euregqa",
    "gold_from_hotpotqa",
    "gold_from_multigov",
    "labels_version",
]


class LabelError(ValueError):
    """A question's gold cannot be established; it must be excluded and listed on its card."""

    def __init__(self, question_id: str, missing: list[str]) -> None:
        super().__init__(f"question {question_id}: unmapped sources {missing}")
        self.question_id = question_id
        self.missing = missing


@dataclass(frozen=True)
class GoldLabels:
    version: str
    node_ids_by_question: dict[str, frozenset[str]]
    path_edges_by_question: dict[str, frozenset[tuple[str, str]]] = field(default_factory=dict)
    excluded: dict[str, str] = field(default_factory=dict)  # question id -> reason


def labels_version(mapping: Mapping[str, Any]) -> str:
    """SHA-256 over the canonical JSON of a label mapping (sorted keys)."""
    blob = json.dumps(mapping, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def edges_among(ids: Iterable[str], kg: Any) -> set[tuple[str, str]]:
    """KG edges whose endpoints are both gold nodes, each as an ordered (a, b) with a < b."""
    nodes = sorted(set(ids))
    return {(a, b) for i, a in enumerate(nodes) for b in nodes[i + 1 :] if kg.has_edge(a, b)}


def gold_from_hotpotqa(q: Any) -> tuple[set[str], set[tuple[str, str]]]:
    """Gold paragraphs' node ids; ``to_kg`` links every gold pair, so the path is all pairs."""
    from graqle.benchmarks.hotpotqa_loader import _sanitize_id

    ids = {_sanitize_id(t) for t in q.gold_titles}
    nodes = sorted(ids)
    edges = {(a, b) for i, a in enumerate(nodes) for b in nodes[i + 1 :]}
    return ids, edges


def gold_from_multigov(q: Any, kg: Any | None = None) -> tuple[set[str], set[tuple[str, str]]]:
    """``key_nodes`` are the gold set; the gold path is the KG edges among them."""
    if kg is None:
        from graqle.benchmarks.multi_governance_kg import build_multi_governance_kg

        kg = build_multi_governance_kg()
    ids = set(q.key_nodes)
    return ids, edges_among(ids, kg)


def gold_from_euregqa(
    q: Mapping[str, Any], mapping: Mapping[str, str], kg: Any
) -> tuple[set[str], set[tuple[str, str]]]:
    """Map a question's source articles to node ids; any unmapped article raises LabelError."""
    articles = list(q.get("source_articles") or [])
    if not articles:
        raise LabelError(str(q.get("id", "?")), ["<no source_articles>"])
    missing = [a for a in articles if a not in mapping]
    if missing:
        raise LabelError(str(q.get("id", "?")), missing)
    ids = {mapping[a] for a in articles}
    return ids, edges_among(ids, kg)
