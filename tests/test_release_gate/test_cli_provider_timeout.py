"""The CLI path (graq release-gate -> _handle_release_gate) honours the provider-timeout env var."""

from __future__ import annotations

import asyncio
import json

import pytest

from graqle.plugins.mcp_dev_server import KogniDevServer
from graqle.release_gate import engine as engine_mod

ENV = "GRAQLE_RELEASE_GATE_PROVIDER_TIMEOUT"


@pytest.fixture
def server():
    srv = KogniDevServer.__new__(KogniDevServer)  # no graph: cap lookup must tolerate it

    async def _review(args):
        return json.dumps({"comments": []})

    async def _predict(args):
        return json.dumps({"risk_score": 0.1, "confidence": 0.99})

    srv._handle_review = _review
    srv._handle_predict = _predict
    return srv


@pytest.fixture
def captured(monkeypatch):
    seen: list[float] = []
    real_gate = engine_mod.ReleaseGateEngine.gate

    async def _gate(self, *a, **kw):
        seen.append(self._timeout)
        return await real_gate(self, *a, **kw)

    monkeypatch.setattr(engine_mod.ReleaseGateEngine, "gate", _gate)
    return seen


def _run(server):
    asyncio.run(server._handle_release_gate({"diff": "diff --git a/x b/x\n+x", "target": "pypi"}))


def test_env_timeout_is_applied(server, captured, monkeypatch):
    monkeypatch.setenv(ENV, "600")
    _run(server)
    assert captured == [600]


@pytest.mark.parametrize("bad", ["abc", "-5", "0", "nan", "inf"])
def test_invalid_env_timeout_falls_back_to_default(server, captured, monkeypatch, bad):
    monkeypatch.setenv(ENV, bad)
    _run(server)
    assert captured == [60]


def test_unset_env_uses_default(server, captured, monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    _run(server)
    assert captured == [60]
