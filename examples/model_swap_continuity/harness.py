"""CR-020 model-swap continuity harness — the pure part (no network, no backends).

Hypothesis H-H1 (CR-020 §1): on a frozen graph, the EVIDENCE a GraQle answer
rests on (activated nodes, lessons, evidence pointers, gate outcome) is
substantially invariant across model backends, while the answer TEXT is not.

This module loads recordings, voids the ones that cannot count, computes the
five continuity metrics, compares cross-backend agreement against each
backend's own run-to-run agreement, locates the continuity floor, and writes a
results artefact that resolves to its inputs by hash.

It never decides what "enough" agreement is: ``delta`` and
``self_consistency_min`` come from the study protocol file, and this module
has no defaults for them.

Honesty rules enforced here, not left to the reader:
* A recording made while the backend silently fell back is VOID (AC-9).
* A recording whose substrate fingerprint differs from the declared snapshot
  is VOID (AC-4).
* A backend that is not self-consistent has its arm VOIDED, not scored (AC-2).
* Synthetic recordings are never mixed with live ones, and a report built
  from synthetic recordings says so at the top (it is not evidence).
* Metrics that cannot be measured yet are reported as unavailable, never as
  0 or 1 (for example, gate outcome until CR-015 wires the gate).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA = "cr020-recording-1"
SNAPSHOT_FIELDS = (
    "snapshot_id",
    "node_count",
    "edge_count",
    "chunk_count",
    "embedding_coverage",
    "vector_index_state",
)
EVIDENCE_METRICS = (
    "activation_jaccard",
    "lesson_node_recall_proxy",
    "evidence_mention_overlap_proxy",
    "gate_agreement",
)
CONTROL_METRIC = "surface_divergence"


# ── loading ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Recording:
    backend_id: str
    question_id: str
    repeat: int
    synthetic: bool
    snapshot: dict[str, Any]
    activated_node_ids: frozenset[str]
    lesson_ids: frozenset[str]
    evidence_pointers: frozenset[str]
    gate_outcome: str | None
    answer: str
    backend: dict[str, Any]
    reasoning_mode: str
    source_file: str
    sha256: str


def file_sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def load_recording(path: Path) -> Recording:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("schema") != SCHEMA:
        raise ValueError(f"{path.name}: schema must be {SCHEMA!r}")
    return Recording(
        backend_id=raw["backend"]["id"],
        question_id=raw["question_id"],
        repeat=int(raw["repeat"]),
        synthetic=bool(raw["synthetic"]),
        snapshot=dict(raw["snapshot"]),
        activated_node_ids=frozenset(raw["activated_node_ids"]),
        lesson_ids=frozenset(raw.get("lesson_ids", [])),
        evidence_pointers=frozenset(raw.get("evidence_pointers", [])),
        gate_outcome=raw.get("gate_outcome"),
        answer=raw.get("answer", ""),
        backend=dict(raw["backend"]),
        reasoning_mode=raw.get("reasoning_mode", ""),
        source_file=path.name,
        sha256=file_sha256(path),
    )


# ── void rules (AC-4, AC-9) ───────────────────────────────────────────────────


def void_reason(rec: Recording, declared_snapshot: Mapping[str, Any]) -> str | None:
    """Why a single recording cannot count, or ``None`` if it can."""
    b = rec.backend
    if b.get("is_fallback") is not False:
        return "is_fallback is not False (AC-9)"
    if b.get("backend_status") != "ok":
        return f"backend_status={b.get('backend_status')!r}"
    if b.get("responded_by") != rec.backend_id:
        return f"answered by {b.get('responded_by')!r}, not the declared backend (silent fallback)"
    if rec.reasoning_mode != "full":
        return f"reasoning_mode={rec.reasoning_mode!r} (degraded run)"
    diffs = [f for f in SNAPSHOT_FIELDS if rec.snapshot.get(f) != declared_snapshot.get(f)]
    if diffs:
        return f"substrate fingerprint differs from declared snapshot on {diffs} (AC-4)"
    return None


# ── metrics (CR-020 §2.1) ─────────────────────────────────────────────────────

NAN = float("nan")


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    """|a ∩ b| / |a ∪ b|; NaN when both are empty (nothing to compare)."""
    union = a | b
    return len(a & b) / len(union) if union else NAN


def lesson_recall(a: frozenset[str], b: frozenset[str], reference: frozenset[str]) -> float:
    """Share of the human-marked relevant lessons that BOTH runs recalled; NaN without a reference."""  # noqa: E501
    return len(a & b & reference) / len(reference) if reference else NAN


def gate_agreement(a: str | None, b: str | None) -> float:
    """1 / 0 when both outcomes exist; NaN (unavailable) when either is missing."""
    if a is None or b is None:
        return NAN
    return 1.0 if a == b else 0.0


_TOKEN = re.compile(r"[a-z0-9]+")


def lexical_similarity(a: str, b: str) -> float:
    """Token-set Jaccard. A PROXY for semantic similarity, labelled as such in the report."""
    ta, tb = set(_TOKEN.findall(a.lower())), set(_TOKEN.findall(b.lower()))
    union = ta | tb
    return len(ta & tb) / len(union) if union else 1.0


def pair_metrics(
    x: Recording,
    y: Recording,
    lesson_reference: frozenset[str],
    similarity: Callable[[str, str], float],
) -> dict[str, float]:
    return {
        "activation_jaccard": jaccard(x.activated_node_ids, y.activated_node_ids),
        "lesson_node_recall_proxy": lesson_recall(x.lesson_ids, y.lesson_ids, lesson_reference),
        "evidence_mention_overlap_proxy": jaccard(x.evidence_pointers, y.evidence_pointers),
        "gate_agreement": gate_agreement(x.gate_outcome, y.gate_outcome),
        "surface_divergence": 1.0 - similarity(x.answer, y.answer),
    }


def _mean(values: Iterable[float]) -> float:
    defined = [v for v in values if not math.isnan(v)]
    return sum(defined) / len(defined) if defined else NAN


# ── protocol ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Protocol:
    """Study protocol. Every field is REQUIRED; nothing here has a default."""

    delta: float
    self_consistency_min: float
    backends_by_size_desc: tuple[str, ...]
    reference_backend: str
    declared_snapshot: dict[str, Any]
    lesson_reference: dict[str, frozenset[str]]
    question_set_sha256: str
    synthetic: bool

    @classmethod
    def load(cls, path: Path) -> Protocol:
        raw = json.loads(path.read_text(encoding="utf-8"))
        required = (
            "delta",
            "self_consistency_min",
            "backends_by_size_desc",
            "reference_backend",
            "declared_snapshot",
            "lesson_reference",
            "question_set_sha256",
            "synthetic",
        )
        missing = [k for k in required if k not in raw]
        if missing:
            raise ValueError(
                f"protocol is missing required fields {missing}; nothing has a default"
            )
        if not 0.0 <= raw["delta"] < 1.0 or not 0.0 < raw["self_consistency_min"] <= 1.0:
            raise ValueError("delta must be in [0, 1) and self_consistency_min in (0, 1]")
        backends = tuple(raw["backends_by_size_desc"])
        if len(backends) < 3:
            raise ValueError("CR-020 requires at least three backends")
        if raw["reference_backend"] not in backends:
            raise ValueError("reference_backend must be one of backends_by_size_desc")
        return cls(
            delta=float(raw["delta"]),
            self_consistency_min=float(raw["self_consistency_min"]),
            backends_by_size_desc=backends,
            reference_backend=raw["reference_backend"],
            declared_snapshot=dict(raw["declared_snapshot"]),
            lesson_reference={q: frozenset(v) for q, v in raw["lesson_reference"].items()},
            question_set_sha256=raw["question_set_sha256"],
            synthetic=bool(raw["synthetic"]),
        )


# ── analysis ──────────────────────────────────────────────────────────────────


@dataclass
class Analysis:
    synthetic: bool
    similarity_method: str
    voided_recordings: list[dict[str, str]] = field(default_factory=list)
    within: dict[str, dict[str, float]] = field(default_factory=dict)
    cross: dict[str, dict[str, float]] = field(default_factory=dict)
    arm_void: dict[str, str] = field(default_factory=dict)
    holds: dict[str, dict[str, bool | None]] = field(default_factory=dict)
    floor: dict[str, Any] = field(default_factory=dict)


def _pairs_within(recs: Sequence[Recording]) -> Iterable[tuple[Recording, Recording]]:
    by_q: dict[str, list[Recording]] = {}
    for r in recs:
        by_q.setdefault(r.question_id, []).append(r)
    for group in by_q.values():
        yield from itertools.combinations(sorted(group, key=lambda r: r.repeat), 2)


def _pairs_cross(
    a: Sequence[Recording], b: Sequence[Recording]
) -> Iterable[tuple[Recording, Recording]]:
    by_q: dict[str, list[Recording]] = {}
    for r in b:
        by_q.setdefault(r.question_id, []).append(r)
    for x in a:
        for y in by_q.get(x.question_id, []):
            yield x, y


def _metric_means(
    pairs: Iterable[tuple[Recording, Recording]],
    protocol: Protocol,
    similarity: Callable[[str, str], float],
) -> dict[str, float]:
    collected: dict[str, list[float]] = {m: [] for m in (*EVIDENCE_METRICS, CONTROL_METRIC)}
    for x, y in pairs:
        ref = protocol.lesson_reference.get(x.question_id, frozenset())
        for k, v in pair_metrics(x, y, ref, similarity).items():
            collected[k].append(v)
    return {k: _mean(v) for k, v in collected.items()}


def analyse(
    recordings: Sequence[Recording],
    protocol: Protocol,
    *,
    similarity: Callable[[str, str], float] = lexical_similarity,
    similarity_method: str = "lexical_proxy",
) -> Analysis:
    if any(r.synthetic != protocol.synthetic for r in recordings):
        raise ValueError("synthetic and live recordings must never be mixed in one analysis")
    result = Analysis(synthetic=protocol.synthetic, similarity_method=similarity_method)

    valid: dict[str, list[Recording]] = {b: [] for b in protocol.backends_by_size_desc}
    for r in recordings:
        if r.backend_id not in valid:
            result.voided_recordings.append(
                {"file": r.source_file, "reason": "backend not in protocol"}
            )
            continue
        reason = void_reason(r, protocol.declared_snapshot)
        if reason:
            result.voided_recordings.append({"file": r.source_file, "reason": reason})
            continue
        valid[r.backend_id].append(r)

    for b, recs in valid.items():
        if len({r.repeat for r in recs}) < 2:
            result.arm_void[b] = "fewer than two valid repeats: no within-backend baseline (AC-2)"
            continue
        result.within[b] = _metric_means(_pairs_within(recs), protocol, similarity)
        act = result.within[b]["activation_jaccard"]
        if math.isnan(act) or act < protocol.self_consistency_min:
            result.arm_void[b] = "not self-consistent: arm voided, not scored (AC-2)"

    ref = protocol.reference_backend
    if ref in result.arm_void:
        result.floor = {"status": "void", "reason": f"reference backend {ref} is void"}
        return result

    for b in protocol.backends_by_size_desc:
        if b == ref or b in result.arm_void:
            continue
        result.cross[b] = _metric_means(_pairs_cross(valid[ref], valid[b]), protocol, similarity)
        result.holds[b] = {}
        for m in EVIDENCE_METRICS:
            # The bar is the REFERENCE backend's run-to-run agreement. Using the
            # lower of the two would let a backend that disagrees with itself
            # pass because it is noisy — a lenient check that looks strict.
            cross, noise = result.cross[b][m], result.within[ref][m]
            result.holds[b][m] = (
                None if math.isnan(cross) or math.isnan(noise) else cross >= noise - protocol.delta
            )

    result.floor = _floor(protocol, result)
    return result


def _floor(protocol: Protocol, a: Analysis) -> dict[str, Any]:
    """Smallest backend down to which continuity holds on every measurable metric (AC-11)."""
    verdicts: list[tuple[str, bool | None]] = []
    for b in protocol.backends_by_size_desc:
        if b == protocol.reference_backend:
            continue
        if b in a.arm_void:
            verdicts.append((b, None))
            continue
        measured = [v for v in a.holds[b].values() if v is not None]
        verdicts.append((b, all(measured) if measured else None))
    floor = None
    for b, ok in verdicts:
        if ok is True:
            floor = b
        else:
            break
    return {
        "per_backend": {b: ok for b, ok in verdicts},
        "holds_down_to": floor,
        "first_failure": next((b for b, ok in verdicts if ok is not True), None),
    }


# ── artefact (AC-7) ───────────────────────────────────────────────────────────


def write_results(
    out_dir: Path,
    analysis: Analysis,
    protocol_path: Path,
    protocol: Protocol,
    recordings: Sequence[Recording],
    run_id: str,
) -> Path:
    """Write results JSON + run log; every input resolves by hash."""
    out_dir.mkdir(parents=True, exist_ok=True)
    body = {
        "schema": "cr020-results-1",
        "run_id": run_id,
        "NOT_EVIDENCE_SYNTHETIC_FIXTURES": analysis.synthetic,
        "protocol_sha256": file_sha256(protocol_path),
        "question_set_sha256": protocol.question_set_sha256,
        "declared_snapshot": protocol.declared_snapshot,
        "recordings": sorted((r.source_file, r.sha256) for r in recordings),
        "similarity_method": analysis.similarity_method,
        "voided_recordings": analysis.voided_recordings,
        "arm_void": analysis.arm_void,
        "within_backend": analysis.within,
        "cross_backend_vs_reference": analysis.cross,
        "continuity_holds": analysis.holds,
        "continuity_floor": analysis.floor,
        "note": "gate_agreement is NaN (unavailable) until CR-015 wires the gate outcome",
    }
    results = out_dir / f"results-{run_id}.json"
    results.write_text(
        json.dumps(_nan_to_none(body), indent=2, sort_keys=True, allow_nan=False),
        encoding="utf-8",
    )
    log = out_dir / f"runlog-{run_id}.jsonl"
    log.write_text(
        json.dumps(
            {"run_id": run_id, "results": results.name, "results_sha256": file_sha256(results)}
        )
        + "\n",
        encoding="utf-8",
    )
    return results


def _nan_to_none(o: Any) -> Any:
    """Undefined metrics are written as null — valid JSON, and never mistaken for 0."""
    if isinstance(o, float) and math.isnan(o):
        return None
    if isinstance(o, dict):
        return {k: _nan_to_none(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_nan_to_none(v) for v in o]
    return o
