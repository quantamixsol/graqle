"""Regenerate the SYNTHETIC fixtures used by the CI test and the offline demo.

These are NOT recordings of real models. Every file carries ``"synthetic": true``
and the analysis refuses to mix them with live recordings. They exist to
exercise the harness logic: void rules, the within-backend baseline, the
continuity comparison and the floor. Protocol values here are test
substitutes, not study settings.

Run:  python examples/model_swap_continuity/make_synthetic_fixtures.py
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "fixtures" / "synthetic"

SNAPSHOT = {
    "snapshot_id": "synthetic-snapshot-1",
    "node_count": 120,
    "edge_count": 340,
    "chunk_count": 410,
    "embedding_coverage": 1.0,
    "vector_index_state": "ONLINE",
}
QUESTIONS = {
    "q1": "Which article covers transparency obligations?",
    "q2": "What must a deployer log for a high-risk system?",
}
GOLD_NODES = {"q1": ["n1", "n2", "n3", "lesson_a"], "q2": ["n4", "n5", "n6", "lesson_b"]}
LESSON_REF = {"q1": ["lesson_a"], "q2": ["lesson_b"]}

# Backends are anonymous slots, listed largest first. Each slot's activation per
# (question, repeat): slot-a (the reference) and slot-b retrieve the same
# evidence; slot-c drifts by one node; slot-d retrieves something else entirely
# (the hard case the floor exists to locate).
BACKENDS = {
    "synthetic:slot-a": lambda q, r: GOLD_NODES[q],
    "synthetic:slot-b": lambda q, r: GOLD_NODES[q],
    "synthetic:slot-c": lambda q, r: (
        GOLD_NODES[q][:3] + (["n9"] if r == 1 else ["lesson_a" if q == "q1" else "lesson_b"])
    ),
    "synthetic:slot-d": lambda q, r: ["x1", "x2", f"x{3 + r}"],
}
ANSWERS = {  # surface text differs across backends (the control)
    "synthetic:slot-a": "Article 13 sets the transparency obligations for providers.",
    "synthetic:slot-b": "Transparency duties are laid down in Article 13 of the Act.",
    "synthetic:slot-c": "It is Article 13, transparency.",
    "synthetic:slot-d": "The regulation mentions many things about systems.",
}


def recording(backend_id: str, q: str, r: int, **overrides: object) -> dict:
    nodes = BACKENDS[backend_id](q, r)
    body = {
        "schema": "cr020-recording-1",
        "synthetic": True,
        "backend": {
            "id": backend_id,
            "is_fallback": False,
            "backend_status": "ok",
            "responded_by": backend_id,
        },
        "question_id": q,
        "repeat": r,
        "snapshot": dict(SNAPSHOT),
        "reasoning_mode": "full",
        "activated_node_ids": nodes,
        "lesson_ids": [n for n in nodes if n.startswith("lesson_")],
        "evidence_pointers": nodes[:2],
        "gate_outcome": None,
        "answer": ANSWERS[backend_id],
    }
    body.update(overrides)
    return body


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    files: dict[str, dict] = {}
    for backend in BACKENDS:
        for q in QUESTIONS:
            for r in (0, 1):
                files[f"{backend.split(':')[1]}__{q}__r{r}.json"] = recording(backend, q, r)
    # void cases the harness must reject
    files["slot-b__q1__r2__silent_fallback.json"] = recording(
        "synthetic:slot-b",
        "q1",
        2,
        backend={
            "id": "synthetic:slot-b",
            "is_fallback": False,
            "backend_status": "ok",
            "responded_by": "synthetic:slot-d",
        },
    )
    files["slot-a__q1__r2__snapshot_drift.json"] = recording(
        "synthetic:slot-a",
        "q1",
        2,
        snapshot={**SNAPSHOT, "node_count": 121},
    )
    for name, body in files.items():
        (OUT / name).write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    questions = OUT / "questions.json"
    questions.write_text(json.dumps(QUESTIONS, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    protocol = {
        "synthetic": True,
        "delta": 0.1,
        "self_consistency_min": 0.5,
        "backends_by_size_desc": list(BACKENDS),
        "reference_backend": "synthetic:slot-a",
        "declared_snapshot": SNAPSHOT,
        "lesson_reference": LESSON_REF,
        "question_set_sha256": "sha256:" + hashlib.sha256(questions.read_bytes()).hexdigest(),
    }
    (OUT / "protocol.json").write_text(
        json.dumps(protocol, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(files)} synthetic recordings + questions.json + protocol.json to {OUT}")


if __name__ == "__main__":
    main()
