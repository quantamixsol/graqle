"""REL-090-REL B-2: capture the layer-OFF fingerprint of an installed graqle build.

Run it in a clean venv that has ``graqle==0.89.0`` installed from PyPI (record the wheel
sha256 with ``pip download --no-deps graqle==0.89.0`` / ``pip hash``), from a checkout of this
repo (only the synthetic test helpers under ``tests/`` are taken from the checkout; the
``graqle`` package under test is the installed one, and the output names the file it came from):

    python scripts/capture_089_off_fingerprint.py OUT.json

Recorded, with no hand-written values:
  (a) ``config_version`` for a default ``DagSettings()``;
  (b) the ``determinism_record`` and the ``policy_refs`` of one recorded event from the
      dag_wire golden scenario (first case of ``scripts/dag_wire_measure.py golden``, layer off).

The same function runs on head under GRAQLE_DAG_DECISION_LAYER=off; the evidence test compares
the two captures.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
# Appended, not prepended: the installed graqle (e.g. 0.89.0) must win over the checkout's copy.
sys.path.append(str(REPO))

import graqle  # noqa: E402
from graqle.assurance import hard_gates as hg  # noqa: E402
from graqle.assurance.baseline import BaselineAdmissionGate  # noqa: E402
from graqle.assurance.hard_gates import default_registry  # noqa: E402
from graqle.assurance.routing_settings import BaselineRoutingSettings  # noqa: E402
from graqle.assurance.settings import DagSettings, config_version  # noqa: E402
from tests.test_assurance.hard_gates._builders import make_settings  # noqa: E402
from tests.test_assurance.test_baseline_admission import _call  # noqa: E402
from tests.test_assurance.test_provenance_recorder import Rig  # noqa: E402

#: The first case of the dag_wire golden scenario (RISKS[0], IMPACTS[0], ACTORS[0]).
CASE = {"risk": "LOW", "impact": 0, "actor": "agent-1"}


class _SpyRecorder:
    """Wraps the real recorder and keeps the policy refs of every recorded event."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.refs: list[list[str]] = []

    def record(self, **kw: Any) -> Any:
        self.refs.append(list(kw["inputs"].policy_refs))
        return self._inner.record(**kw)


def _off_settings() -> Any:
    settings = make_settings()
    if "decision_layer" in type(settings).model_fields:  # absent on 0.89.0: that build has no layer
        settings = settings.model_copy(update={"decision_layer": "off"})
    return settings


def capture() -> dict[str, Any]:
    original = hg._rbac_with_deadline
    hg._rbac_with_deadline = lambda *_a, **_k: "ok"  # same stub as dag_wire_measure.py golden
    try:
        with tempfile.TemporaryDirectory() as tmp:
            rig = Rig(Path(tmp))
            spy = _SpyRecorder(rig.rec)
            gate = BaselineAdmissionGate(
                registry=default_registry(),
                settings=_off_settings(),
                recorder=spy,
                routing=BaselineRoutingSettings(),
                clock=rig.clock,
            )
            verdict = gate.evaluate(*_call(risk=CASE["risk"], impact=CASE["impact"], actor=CASE["actor"]))
            if len(spy.refs) != 1:
                raise RuntimeError(f"expected exactly one recorded event, got {len(spy.refs)}")
            record = verdict.verdict.determinism_record.model_dump(mode="json")
            policy_refs = spy.refs[0]
    finally:
        hg._rbac_with_deadline = original
    return {
        "graqle_version": getattr(graqle, "__version__", None),
        "graqle_file": graqle.__file__,
        "python": platform.python_version(),
        "decision_layer_env": os.environ.get("GRAQLE_DAG_DECISION_LAYER"),
        "config_version_default_settings": config_version(DagSettings()),
        "case": CASE,
        "determinism_record": record,
        "policy_refs": policy_refs,
    }


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(capture(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
