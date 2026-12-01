"""CR-COMM-02 — the ``graq doctor`` edition line.

A new Community user who hits a commercial-only command (``graq studio``,
``graq serve``, PR #393) has no way to know beforehand which edition their
install is. ``graq doctor`` must show the detected edition up front, every
run, not just under ``--verbose`` — this is the first command a user runs
after install.

Mirrors the existing ``test_doctor_neo4j_activation_line.py`` convention:
assert observable behaviour (the returned check tuple, and the printed
report), not source strings.
"""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from graqle.cli.commands import doctor as doctor_mod
from graqle.edition import Edition


class TestCheckEditionFunction:
    def test_reports_community(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("graqle.edition.detect_edition", lambda: Edition.COMMUNITY)
        status, label, detail = doctor_mod._check_edition()
        assert status == doctor_mod.PASS
        assert label == "Edition"
        assert detail == "community"

    def test_reports_commercial(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("graqle.edition.detect_edition", lambda: Edition.STUDIO)
        status, label, detail = doctor_mod._check_edition()
        assert status == doctor_mod.PASS
        assert label == "Edition"
        assert detail == "studio"


def _run_doctor_capture_stdout(monkeypatch: pytest.MonkeyPatch) -> str:
    buffer = io.StringIO()
    monkeypatch.setattr(doctor_mod, "console", Console(file=buffer, width=200))
    doctor_mod.doctor_command(verbose=False, fix=False)
    return buffer.getvalue()


class TestDoctorCommandShowsEditionByDefault:
    """The edition line must appear WITHOUT --verbose (acceptance criterion 1)."""

    def test_community_edition_line_in_default_output(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("graqle.edition.detect_edition", lambda: Edition.COMMUNITY)
        output = _run_doctor_capture_stdout(monkeypatch)
        assert "community" in output.lower()

    def test_commercial_edition_line_in_default_output(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("graqle.edition.detect_edition", lambda: Edition.STUDIO)
        output = _run_doctor_capture_stdout(monkeypatch)
        assert "studio" in output.lower()
