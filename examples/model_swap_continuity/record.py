"""Record LIVE recordings for the CR-020 continuity study (network, costs money).

Never run in CI. Run it deliberately, against a frozen graph snapshot:

    python examples/model_swap_continuity/record.py \
        --graph snapshot.json --snapshot-id snap-2026-09-28 \
        --questions questions.json --repeats 3 --out recordings/ \
        --backend <provider-a>:<model-a> \
        --backend <provider-b>:<model-b> \
        --backend <provider-c>:<model-c>

``<provider>`` is the name of a backend class in ``graqle.backends.api`` (for
example ``foo`` for ``FooBackend``); the study reports them as slots A, B, C.

Each (backend, question, repeat) becomes one JSON recording carrying the
evidence layer (activated nodes, lessons, evidence pointers, gate outcome) and
the backend identity. A recording made while the backend silently fell back is
still written (so the failure is visible) but carries the facts that make
harness.void_reason() reject it (AC-9).
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

SCHEMA = "cr020-recording-1"


def build_backend(spec: str) -> Any:
    """``provider:model`` → a REAL backend. The mock backend is refused outright."""
    provider, _, model = spec.partition(":")
    from graqle.backends import api

    factories = {
        name[: -len("Backend")].lower(): cls
        for name, cls in vars(api).items()
        if name.endswith("Backend") and isinstance(cls, type) and name != "Backend"
    }
    if provider not in factories or not model:
        raise SystemExit(f"--backend must be one of {sorted(factories)}:<model>, got {spec!r}")
    return factories[provider](model=model)


def backend_identity(backend: Any, declared_id: str) -> dict[str, Any]:
    """Facts about who ACTUALLY answered, for harness.void_reason (AC-9).

    ``backend_status`` is not set on the fallback path, so it cannot be trusted
    alone: this records ``is_fallback`` (the mock sets it), refuses the mock
    class outright, and asks a fallback chain which member really answered.
    """
    from graqle.backends.mock import MockBackend

    if isinstance(backend, MockBackend):
        return {
            "id": declared_id,
            "is_fallback": True,
            "backend_status": "mock",
            "responded_by": "mock",
        }
    responded_by = declared_id
    last_used = getattr(backend, "last_used", None)
    if isinstance(last_used, str) and last_used and last_used != getattr(backend, "name", None):
        responded_by = last_used  # a chain answered with a different member
    return {
        "id": declared_id,
        "is_fallback": bool(getattr(backend, "is_fallback", False)),
        "backend_status": "ok",
        "responded_by": responded_by,
    }


def fingerprint(graph: Any, snapshot_id: str) -> dict[str, Any]:
    nodes = list(graph.nodes.values())
    embedded = sum(1 for n in nodes if getattr(n, "embedding", None) is not None)
    return {
        "snapshot_id": snapshot_id,
        "node_count": len(nodes),
        "edge_count": len(graph.edges),
        "chunk_count": sum(len(n.properties.get("chunks", []) or []) for n in nodes),
        "embedding_coverage": round(embedded / len(nodes), 6) if nodes else 0.0,
        "vector_index_state": "IN_MEMORY_JSON",
    }


def evidence_layer(graph: Any, active: list[str], answer: str) -> dict[str, list[str]]:
    """Lessons = activated LESSON nodes; evidence = activated nodes the answer names."""
    text = answer.lower()
    lessons, cited = [], []
    for nid in active:
        node = graph.nodes.get(nid)
        if node is None:
            continue
        if str(getattr(node, "entity_type", "")).upper() == "LESSON":
            lessons.append(nid)
        label = str(getattr(node, "label", "") or "")
        if nid.lower() in text or (len(label) > 3 and re.search(re.escape(label.lower()), text)):
            cited.append(nid)
    return {"lesson_ids": sorted(lessons), "evidence_pointers": sorted(cited)}


async def record_one(
    graph: Any, backend: Any, spec: str, qid: str, question: str, repeat: int, snap: dict[str, Any]
) -> dict[str, Any]:
    graph.set_default_backend(backend)
    result = await graph.areason(question)
    identity = backend_identity(backend, spec)
    if getattr(result, "backend_status", "ok") != "ok":
        identity["backend_status"] = result.backend_status
    return {
        "schema": SCHEMA,
        "synthetic": False,
        "backend": identity,
        "question_id": qid,
        "repeat": repeat,
        "snapshot": snap,
        "reasoning_mode": getattr(result, "reasoning_mode", ""),
        "activated_node_ids": list(result.active_nodes),
        **evidence_layer(graph, list(result.active_nodes), result.answer),
        "gate_outcome": None,  # CR-015 wires the DAG gate; unavailable until then
        "answer": result.answer,
        "recorded_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


async def main_async(args: argparse.Namespace) -> int:
    from graqle.core.graph import Graqle

    graph = Graqle.from_json(str(args.graph))
    snap = fingerprint(graph, args.snapshot_id)
    questions = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=True)
    for spec in args.backend:
        backend = build_backend(spec)
        for qid, question in questions.items():
            for r in range(args.repeats):
                rec = await record_one(graph, backend, spec, qid, question, r, snap)
                name = f"{spec.replace(':', '_').replace('/', '_')}__{qid}__r{r}.json"
                (args.out / name).write_text(
                    json.dumps(rec, indent=2, sort_keys=True) + "\n", encoding="utf-8"
                )
                print(f"recorded {name}")
    print(f"snapshot fingerprint: {json.dumps(snap)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Record live CR-020 recordings (network, costs money).")
    p.add_argument("--graph", type=Path, required=True)
    p.add_argument("--snapshot-id", required=True)
    p.add_argument("--questions", type=Path, required=True)
    p.add_argument("--backend", action="append", required=True)
    p.add_argument("--repeats", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args(argv)
    if len(args.backend) < 3 or args.repeats < 2:
        raise SystemExit("CR-020 needs at least three backends and at least two repeats each")
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    sys.exit(main())
