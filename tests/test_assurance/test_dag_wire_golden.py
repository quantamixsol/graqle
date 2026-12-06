"""DAG-WIRE-01 AC-2: with the decision layer off, every baseline verdict equals the 0.89.0 capture.

``evidence/rel-090/dag_wire_golden_0.89.0.json`` was generated from the PyPI 0.89.0 tree with
``scripts/dag_wire_measure.py golden``; it is byte-identical to the capture taken on master
before the decision layer was wired in. Synthetic fixtures only.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from graqle.assurance import hard_gates as hg

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "evidence" / "rel-090" / "dag_wire_golden_0.89.0.json"
MEASURE = REPO / "scripts" / "dag_wire_measure.py"


@pytest.fixture(autouse=True)
def _rbac_ok(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(hg, "_rbac_with_deadline", lambda *_a, **_k: "ok")


def _load_measure():
    spec = importlib.util.spec_from_file_location("dag_wire_measure", MEASURE)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_golden_file_present_and_non_empty():
    cases = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert isinstance(cases, list) and cases


def test_layer_off_verdicts_equal_0_89_0_golden(tmp_path: Path):
    out = tmp_path / "now.json"
    _load_measure().golden(out)
    assert json.loads(out.read_text(encoding="utf-8")) == json.loads(
        GOLDEN.read_text(encoding="utf-8")
    )
