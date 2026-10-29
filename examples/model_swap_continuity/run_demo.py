"""Analyse a directory of recordings against a protocol and print the continuity report.

Offline and hermetic: it reads JSON files only.

    python examples/model_swap_continuity/run_demo.py                    # synthetic fixtures
    python examples/model_swap_continuity/run_demo.py --fixtures DIR --protocol FILE --out DIR
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from harness import Protocol, analyse, load_recording, write_results  # noqa: E402


def _fmt(v: float | None) -> str:
    return "  n/a " if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:6.3f}"


def main(argv: list[str] | None = None) -> int:
    default = HERE / "fixtures" / "synthetic"
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--fixtures", type=Path, default=default)
    p.add_argument("--protocol", type=Path, default=default / "protocol.json")
    p.add_argument("--out", type=Path, default=None, help="write results JSON + run log here")
    p.add_argument("--run-id", default="demo")
    args = p.parse_args(argv)

    protocol = Protocol.load(args.protocol)
    recordings = [
        load_recording(f)
        for f in sorted(args.fixtures.glob("*.json"))
        if f.name not in ("protocol.json", "questions.json")
    ]
    a = analyse(recordings, protocol)

    if a.synthetic:
        print("*** SYNTHETIC FIXTURES — this demonstrates the harness; it is NOT evidence ***\n")
    print(
        f"recordings: {len(recordings)}   voided: {len(a.voided_recordings)}   "
        f"surface similarity: {a.similarity_method}"
    )
    for v in a.voided_recordings:
        print(f"  VOID {v['file']}: {v['reason']}")
    for b, why in a.arm_void.items():
        print(f"  ARM VOID {b}: {why}")
    print(
        f"\n{'backend':28} {'activation':>10} {'lessons':>8} {'evidence':>9} {'gate':>6} {'surface':>8}"  # noqa: E501
    )
    for b, cross in a.cross.items():
        row = [
            cross[m]
            for m in (
                "activation_jaccard",
                "lesson_node_recall_proxy",
                "evidence_mention_overlap_proxy",
                "gate_agreement",
                "surface_divergence",
            )
        ]
        print(f"{b:28} " + " ".join(_fmt(v) for v in row))
    print(
        f"\ncontinuity holds down to: {a.floor.get('holds_down_to')}   "
        f"first failure: {a.floor.get('first_failure')}"
    )
    if args.out:
        path = write_results(args.out, a, args.protocol, protocol, recordings, args.run_id)
        print(f"results: {path}")
    print(json.dumps(a.floor["per_backend"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
