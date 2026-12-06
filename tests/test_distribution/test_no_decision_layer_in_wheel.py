"""The 0.90 wheel ships the decision layer; the trade-secret denylist still holds.

Owner decision (2026-12): 0.90 ships the decision layer, default ON, and the
trade-secret wheel gate passes on that wheel. This replaces the earlier
pre-0.90 guard that asserted the layer was absent from the package tree.

The wheel is built from ``packages = ["graqle"]`` plus the ``artifacts`` and
``force-include`` entries in ``pyproject.toml``, so checking the package tree
and the build config covers what reaches the wheel without needing a build.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GRAQLE_PKG = REPO_ROOT / "graqle"
PYPROJECT = REPO_ROOT / "pyproject.toml"
WHEEL_GATE = REPO_ROOT / "scripts" / "ci" / "trade_secret_wheel_gate.py"

LAYER_PKG = GRAQLE_PKG / "assurance" / "decision_layer"
_BYTECODE_DIRS = {"__pycache__"}


def _packaged_paths() -> list[str]:
    """Every file path under the package tree (POSIX, repo-relative), bytecode caches excluded."""
    return [
        p.relative_to(REPO_ROOT).as_posix()
        for p in GRAQLE_PKG.rglob("*")
        if p.is_file() and not _BYTECODE_DIRS.intersection(p.parts)
    ]


def _load_wheel_gate():
    spec = importlib.util.spec_from_file_location("_ts_wheel_gate", WHEEL_GATE)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_decision_layer_is_in_package_tree() -> None:
    paths = _packaged_paths()
    assert paths, "package tree scan found no files; the scan is broken"
    shipped = [p for p in paths if p.startswith("graqle/assurance/decision_layer/") and p.endswith(".py")]
    assert shipped, "decision layer must ship in the 0.90 wheel"
    assert (LAYER_PKG / "__init__.py").is_file()


def test_build_config_packages_the_graqle_tree_without_excluding_the_layer() -> None:
    text = PYPROJECT.read_text(encoding="utf-8")
    assert 'packages = ["graqle"]' in text, "wheel package config changed; revisit this test"
    assert "decision_layer" not in text.lower(), "the layer must not be excluded from the wheel"


def test_build_config_excludes_every_denylisted_path() -> None:
    gate = _load_wheel_gate()
    deny = set(gate._DENY_LIST)
    assert deny, "wheel gate denylist is empty; the check is broken"
    text = PYPROJECT.read_text(encoding="utf-8")
    missing = [p for p in sorted(deny) if f'"{p}"' not in text]
    assert missing == []
