"""The 0.90 wheel ships the decision layer; the trade-secret denylist still holds.

Owner decision (2026-12): 0.90 ships the decision layer, default ON, and the
trade-secret wheel gate passes on that wheel. This replaces the earlier
pre-0.90 guard that asserted the layer was absent from the package tree.

The wheel is built from ``packages = ["graqle"]`` plus the ``artifacts`` and
``force-include`` entries in ``pyproject.toml``, so checking the package tree
and the build config covers what reaches the wheel without needing a build.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
import zipfile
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


def _run_wheel_gate(tmp_path: Path, record_paths: list[str]) -> subprocess.CompletedProcess[str]:
    """Run the gate's public CLI entry point on a synthetic wheel listing ``record_paths``."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    wheel = tmp_path / "graqle-0.0.0-py3-none-any.whl"
    record = "".join(f"{p},sha256=x,1\n" for p in record_paths)
    with zipfile.ZipFile(wheel, "w") as zf:
        zf.writestr("graqle-0.0.0.dist-info/RECORD", record)
    return subprocess.run(
        [sys.executable, str(WHEEL_GATE), "--wheel", str(wheel)],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=REPO_ROOT,
    )


def _gate_deny_list(tmp_path: Path) -> set[str]:
    """The deny list as the gate reports it on a passing run (no private attribute access)."""
    proc = _run_wheel_gate(tmp_path, ["graqle/__init__.py"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    match = re.search(r"Deny list checked \(\d+ entries\): (\[.*\])", proc.stdout)
    assert match, proc.stdout
    return set(ast.literal_eval(match.group(1)))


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


def test_wheel_gate_passes_a_wheel_that_ships_the_decision_layer(tmp_path: Path) -> None:
    layer = "graqle/assurance/decision_layer/__init__.py"
    proc = _run_wheel_gate(tmp_path, ["graqle/__init__.py", layer])
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_wheel_gate_fails_closed_on_a_denylisted_path(tmp_path: Path) -> None:
    denied = sorted(_gate_deny_list(tmp_path / "probe"))[0]
    proc = _run_wheel_gate(tmp_path / "bad", ["graqle/__init__.py", denied])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "VIOLATION" in proc.stdout


def test_build_config_excludes_every_denylisted_path(tmp_path: Path) -> None:
    deny = _gate_deny_list(tmp_path)
    assert deny, "wheel gate denylist is empty; the check is broken"
    text = PYPROJECT.read_text(encoding="utf-8")
    missing = [p for p in sorted(deny) if f'"{p}"' not in text]
    assert missing == []
