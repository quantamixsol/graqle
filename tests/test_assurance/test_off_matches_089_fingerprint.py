"""REL-090-REL B-2: with the decision layer OFF, head reproduces the graqle 0.89.0 fingerprint.

The reference file was captured from graqle==0.89.0 installed from PyPI
(see evidence/rel-090/capture_run.txt for the wheel sha256) by scripts/capture_089_off_fingerprint.py.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
REFERENCE = REPO / "evidence" / "rel-090" / "off_fingerprint_0.89.0.json"
SCRIPT = REPO / "scripts" / "capture_089_off_fingerprint.py"


def _load_capture():
    spec = importlib.util.spec_from_file_location("capture_089_off_fingerprint", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.capture


def test_reference_file_is_a_real_089_capture() -> None:
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    assert reference["graqle_version"] == "0.89.0"
    assert "site-packages" in reference["graqle_file"]


@pytest.mark.parametrize("key", ["config_version_default_settings", "determinism_record", "policy_refs"])
def test_head_layer_off_equals_089(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    monkeypatch.setenv("GRAQLE_DAG_DECISION_LAYER", "off")
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    head = _load_capture()()
    assert head[key] == reference[key]
