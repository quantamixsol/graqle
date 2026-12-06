"""The vendored graqle/licensing/crl.token verifies against the shipped trusted keys."""

from __future__ import annotations

from pathlib import Path

import graqle.licensing as lic_pkg
from graqle.licensing import manager
from graqle.licensing.crl import verify_crl

CRL = Path(lic_pkg.__file__).with_name("crl.token")


def test_vendored_crl_present():
    assert CRL.is_file()


def test_vendored_crl_verifies_against_trusted_manifest(monkeypatch):
    monkeypatch.delenv("GRAQLE_LICENSE_PUBLIC_KEYS", raising=False)
    monkeypatch.setattr(manager, "_trusted_manifest_loaded", False)
    monkeypatch.setattr(manager, "_trusted_license_manifest", None)
    manifest = manager._get_trusted_license_manifest()
    assert manifest is not None
    crl = verify_crl(CRL.read_text(encoding="utf-8").strip(), manifest)
    assert crl is not None
    assert crl.sequence == 1


def test_tampered_vendored_crl_is_rejected(monkeypatch):
    monkeypatch.delenv("GRAQLE_LICENSE_PUBLIC_KEYS", raising=False)
    monkeypatch.setattr(manager, "_trusted_manifest_loaded", False)
    monkeypatch.setattr(manager, "_trusted_license_manifest", None)
    manifest = manager._get_trusted_license_manifest()
    msg, kid, sig = CRL.read_text(encoding="utf-8").strip().split(".")
    bad_sig = sig[:-2] + ("AA" if not sig.endswith("AA") else "BB")
    assert verify_crl(".".join((msg, kid, bad_sig)), manifest) is None
