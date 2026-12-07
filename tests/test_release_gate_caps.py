"""Release Gate honours activation.max_nodes and a configurable provider timeout."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from graqle.core.graph import ACTIVATION_NODE_CAP
from graqle.plugins.mcp_dev_server import KogniDevServer
from graqle.release_gate import ReleaseGateEngine, ReviewSummary, PredictionSummary

CONFIGURED_CAP = 12


class _SlowReview:
    async def review(self, diff, focus="correctness"):
        await asyncio.sleep(5)
        return ReviewSummary()


class _FastPredict:
    async def predict(self, diff, target):
        return PredictionSummary(risk_score=0.1, confidence=0.99)


def test_engine_provider_timeout_is_configurable():
    engine = ReleaseGateEngine(_SlowReview(), _FastPredict(), provider_timeout_seconds=0.05)
    verdict = asyncio.run(engine.gate("diff --git a b", "pypi"))
    assert verdict.verdict.value == "BLOCK"
    assert verdict.prediction_reasons == ("review_timeout",)


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf"), True, "30"])
def test_invalid_timeout_falls_back_to_default(bad):
    from graqle.release_gate import engine as eng

    gate = ReleaseGateEngine(_SlowReview(), _FastPredict(), provider_timeout_seconds=bad)
    assert gate._timeout == eng._PROVIDER_TIMEOUT_SECONDS


def _server_with_cap_probe(configured):
    seen: list = []
    server = KogniDevServer.__new__(KogniDevServer)
    graph = SimpleNamespace(
        config=SimpleNamespace(activation=SimpleNamespace(max_nodes=configured))
    )
    server._load_graph = lambda: graph

    async def _review(args):
        seen.append(("review", ACTIVATION_NODE_CAP.get()))
        return json.dumps({"summary": "ok", "comments": []})

    async def _predict(args):
        seen.append(("predict", ACTIVATION_NODE_CAP.get()))
        return json.dumps({"risk_score": 0.1, "confidence": 0.99})

    server._handle_review = _review
    server._handle_predict = _predict
    return server, seen


def test_gate_sets_node_cap_for_review_and_predict_then_resets():
    server, seen = _server_with_cap_probe(CONFIGURED_CAP)
    assert ACTIVATION_NODE_CAP.get() is None
    raw = asyncio.run(
        server._handle_release_gate({"diff": "diff --git a b", "target": "pypi"})
    )
    assert json.loads(raw)["verdict"] in {"CLEAR", "WARN", "BLOCK"}
    assert seen == [("review", CONFIGURED_CAP), ("predict", CONFIGURED_CAP)]
    assert ACTIVATION_NODE_CAP.get() is None


def test_gate_without_valid_config_sets_no_cap():
    server, seen = _server_with_cap_probe(0)
    asyncio.run(server._handle_release_gate({"diff": "diff --git a b", "target": "pypi"}))
    assert [c for _, c in seen] == [None, None]


def test_gate_timeout_from_env(monkeypatch):
    server, _ = _server_with_cap_probe(CONFIGURED_CAP)

    async def _slow(args):
        await asyncio.sleep(5)
        return "{}"

    server._handle_review = _slow
    monkeypatch.setenv("GRAQLE_RELEASE_GATE_PROVIDER_TIMEOUT", "0.05")
    raw = asyncio.run(server._handle_release_gate({"diff": "diff --git a b", "target": "pypi"}))
    assert json.loads(raw)["verdict"] == "BLOCK"


@pytest.mark.parametrize("cap", [None, 2])
def test_areason_does_not_mutate_shared_max_nodes(sample_graph, cap, monkeypatch):
    from graqle.backends.mock import MockBackend

    # Isolate from the community reasoning quota consumed by earlier tests in the process.
    monkeypatch.setenv("GRAQLE_ENFORCE_CAPS", "0")
    sample_graph.set_default_backend(MockBackend(response="Answer. Confidence: 85%"))
    sample_graph.config.activation.max_nodes = 7
    token = ACTIVATION_NODE_CAP.set(cap)
    try:
        asyncio.run(sample_graph.areason("What relates the concepts?", max_rounds=1))
    finally:
        ACTIVATION_NODE_CAP.reset(token)
    assert sample_graph.config.activation.max_nodes == 7
