"""DAG-WIRE-01 measurement helper (AC-2 golden capture, AC-6 timing).

Runs unchanged on the PR base commit and on head. It builds the baseline admission gate the way
tests/test_assurance/test_baseline_admission.py does, with the decision layer off, and either
dumps the deterministic projection of every verdict (``golden``) or times ``evaluate`` (``bench``).

    python scripts/dag_wire_measure.py golden OUT.json
    python scripts/dag_wire_measure.py bench OUT.json MODE REPEATS     # MODE: base | off | default

MODE ``base``/``off`` build the gate with no layer arguments (layer off); MODE ``default`` builds
the gate the way the default provider does on head (layer graph, no provider configured).
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from graqle.assurance import hard_gates as hg  # noqa: E402
from graqle.assurance.baseline import BaselineAdmissionGate  # noqa: E402
from graqle.assurance.hard_gates import default_registry  # noqa: E402
from graqle.assurance.routing_settings import BaselineRoutingSettings  # noqa: E402
from tests.test_assurance.hard_gates._builders import make_settings  # noqa: E402
from tests.test_assurance.test_baseline_admission import _call  # noqa: E402
from tests.test_assurance.test_provenance_recorder import Rig  # noqa: E402

RISKS = ("LOW", "MEDIUM", "HIGH", "CRITICAL", "???")
IMPACTS = (0, 1, 5, None)
ACTORS = ("agent-1", "agent-2")


def _settings(off: bool):
    s = make_settings()
    if off and "decision_layer" in type(s).model_fields:
        s = s.model_copy(update={"decision_layer": "off"})
    return s


def _gate(tmp: Path, mode: str):
    rig = Rig(tmp)
    kw = dict(
        registry=default_registry(),
        settings=_settings(off=(mode != "default")),
        recorder=rig.rec,
        routing=BaselineRoutingSettings(),
        clock=rig.clock,
    )
    if mode == "default":
        from graqle.assurance.decision_layer import default_wiring as dw

        w = dw.resolve_layer_wiring()
        kw.update(layer_mode="graph", layer_stage=w.stage)
    return BaselineAdmissionGate(**kw), rig


def _git(*a: str) -> str:
    return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True).stdout.strip()


def golden(out: Path) -> None:
    cases = []
    with tempfile.TemporaryDirectory() as d:
        gate, _ = _gate(Path(d), "off")
        for actor in ACTORS:
            for risk in RISKS:
                for impact in IMPACTS:
                    v = gate.evaluate(*_call(risk=risk, impact=impact, actor=actor))
                    vv = v.verdict
                    cases.append(
                        {
                            "case": {"risk": risk, "impact": impact, "actor": actor},
                            "outcome": v.outcome.value,
                            "decisive_rule": v.decisive_rule,
                            "reason_codes": v.reason_codes,
                            "evaluation_errors": vv.evaluation_errors,
                            "hard_gate_results": [h.model_dump(mode="json") for h in vv.hard_gate_results],
                            "cap_applied": vv.cap_applied,
                            "impact_tier": str(v.impact_tier),
                            "summary": v.summary,
                            "evaluated_at": vv.evaluated_at.isoformat(),
                        }
                    )
    out.write_text(json.dumps(cases, indent=1, sort_keys=True) + "\n")


def bench(out: Path, mode: str, repeats: int) -> None:
    corpus = [(r, i, a) for a in ACTORS for r in RISKS for i in IMPACTS]
    samples = []
    with tempfile.TemporaryDirectory() as d:
        gate, _ = _gate(Path(d), mode)
        for r, i, a in corpus:  # warm-up pass, not timed
            gate.evaluate(*_call(risk=r, impact=i, actor=a))
        for _ in range(repeats):
            t0 = time.perf_counter()
            for r, i, a in corpus:
                gate.evaluate(*_call(risk=r, impact=i, actor=a))
            samples.append(time.perf_counter() - t0)
    samples.sort()
    res = {
        "mode": mode,
        "commit": _git("rev-parse", "HEAD"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "corpus_size": len(corpus),
        "repeats": repeats,
        "raw_seconds_per_pass": samples,
        "median_seconds_per_pass": samples[len(samples) // 2],
    }
    out.write_text(json.dumps(res, indent=1) + "\n")


if __name__ == "__main__":
    # Stub the RBAC deadline call only when run as a script; importing this module (the golden
    # test loads it) must not patch hard_gates globally (M-6). The test patches it per test.
    hg._rbac_with_deadline = lambda *_a, **_k: "ok"
    if sys.argv[1] == "golden":
        golden(Path(sys.argv[2]))
    else:
        bench(Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
