"""DAG-WIRE-01: the decision layer is wired into the default provider; the switch is OFF by default in 0.90.

Synthetic fixtures only; no ontology, rulebook or threshold is used here.
"""

from __future__ import annotations

import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from graqle.assurance import hard_gates as hg
from graqle.assurance.baseline import BASELINE_RULE_ID, BaselineAdmissionGate
from graqle.assurance.decision_layer import default_wiring as dw
from graqle.assurance.decision_layer.bridge import NOT_APPLICABLE
from graqle.assurance.hard_gates import default_registry
from graqle.assurance.outcomes import GateOutcome
from graqle.assurance.routing_settings import BaselineRoutingSettings
from graqle.assurance.settings import DagSettings, config_version
from graqle.config.exceptions import ConfigurationError

from .hard_gates._builders import make_settings
from .test_baseline_admission import _call
from .test_provenance_recorder import Rig

_CORPUS = [(risk, impact) for risk in ("LOW", "MEDIUM", "HIGH", "???") for impact in (0, 1, None)]


@pytest.fixture(autouse=True)
def _rbac_ok(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(hg, "_rbac_with_deadline", lambda *_a, **_k: "ok")


@pytest.fixture(autouse=True)
def _clean_provider():
    dw.clear_layer_provider()
    yield
    dw.clear_layer_provider()


def _gate(tmp_path: Path, **kw) -> BaselineAdmissionGate:
    tmp_path.mkdir(parents=True, exist_ok=True)
    rig = Rig(tmp_path)
    return BaselineAdmissionGate(
        registry=default_registry(),
        settings=make_settings(),
        recorder=rig.rec,
        routing=BaselineRoutingSettings(),
        clock=rig.clock,
        **kw,
    )


def _stage(outcome):
    def stage(candidate, ctx):
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(outcome=outcome)

    return stage


def test_ac1_default_setting_is_off_and_fingerprint_differs_only_by_the_switch() -> None:
    off = make_settings()
    assert off.decision_layer == "off"
    on = off.model_copy(update={"decision_layer": "graph"})
    assert config_version(on) != config_version(off)
    assert isinstance(on, DagSettings)


def test_ac1_env_var_enables_the_layer_through_load_dag_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from graqle.assurance import settings as settings_mod

    monkeypatch.delenv("GRAQLE_DAG_DECISION_LAYER", raising=False)
    monkeypatch.delenv("GRAQLE_DAG_ENABLED", raising=False)
    settings_mod.reset_dag_settings_cache()
    try:
        assert settings_mod.load_dag_settings().decision_layer == "off"
        monkeypatch.setenv("GRAQLE_DAG_DECISION_LAYER", "graph")
        assert settings_mod.load_dag_settings().decision_layer == "graph"
    finally:
        settings_mod.reset_dag_settings_cache()


def test_ac2_off_is_the_no_layer_path(tmp_path: Path) -> None:
    plain = _gate(tmp_path / "a")
    off = _gate(tmp_path / "b", layer_mode="off", layer_stage=_stage("DENY"))
    for risk, impact in _CORPUS:
        a = plain.evaluate(*_call(risk=risk, impact=impact))
        b = off.evaluate(*_call(risk=risk, impact=impact))
        assert (a.outcome, a.decisive_rule, a.reason_codes) == (b.outcome, b.decisive_rule, b.reason_codes)


def test_ac3_no_provider_is_pass_through_with_no_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wiring = dw.resolve_layer_wiring()
    assert (wiring.mode, wiring.provider_configured) == ("pass-through", False)
    baseline_gate = _gate(tmp_path / "a")
    layered = _gate(tmp_path / "b", layer_mode="graph", layer_stage=wiring.stage)

    def boom(*_a, **_k):
        raise AssertionError("network call")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    for risk, impact in _CORPUS:
        a = baseline_gate.evaluate(*_call(risk=risk, impact=impact))
        b = layered.evaluate(*_call(risk=risk, impact=impact))
        assert (a.outcome, a.decisive_rule, a.reason_codes) == (b.outcome, b.decisive_rule, b.reason_codes)
        assert b.verdict.evaluation_errors == a.verdict.evaluation_errors
    assert wiring.stage(None, None).outcome == NOT_APPLICABLE


@pytest.mark.parametrize(
    "provider,missing",
    [
        (dw.LayerProvider(ontology=object()), "extractor, stage"),
        (dw.LayerProvider(extractor=object(), stage=_stage("PERMIT")), "ontology"),
    ],
)
def test_ac4_partial_provider_is_a_configuration_error(provider, missing) -> None:
    dw.configure_layer_provider(provider)
    with pytest.raises(ConfigurationError, match="missing: " + missing):
        dw.resolve_layer_wiring()


def test_full_provider_is_active() -> None:
    stage = _stage("PERMIT")
    dw.configure_layer_provider(dw.LayerProvider(ontology=object(), extractor=object(), stage=stage))
    wiring = dw.resolve_layer_wiring()
    assert (wiring.mode, wiring.provider_configured, wiring.stage) == ("active", True, stage)


def test_ac5_layer_can_tighten_but_never_loosen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(name: str, outcome, risk="LOW", impact=0):
        gate = _gate(tmp_path / name, layer_mode="graph", layer_stage=_stage(outcome))
        return gate.evaluate(*_call(risk=risk, impact=impact))

    assert run("p", "PERMIT").outcome is GateOutcome.EXECUTE  # layer cannot add a veto it did not make
    assert run("d", "DENY").outcome is GateOutcome.REJECT
    assert run("h", "HOLD").outcome is GateOutcome.HOLD
    assert run("e", RuntimeError("x")).outcome is GateOutcome.ESCALATE  # fail closed
    assert run("u", "garbage").outcome is GateOutcome.ESCALATE
    assert run("n", None).outcome is GateOutcome.ESCALATE
    # a base HOLD is never lifted by PERMIT
    assert run("ph", "PERMIT", impact=1).outcome is GateOutcome.HOLD
    # layer decisive rule is recorded only when it tightened
    assert run("dr", "DENY").decisive_rule != BASELINE_RULE_ID
    assert run("pr", "PERMIT").decisive_rule == BASELINE_RULE_ID
    # hard-gate REJECT wins over a layer PERMIT
    monkeypatch.setattr(hg, "_rbac_with_deadline", lambda *_a, **_k: "actor_unauthorized")
    assert run("v", "PERMIT").outcome is GateOutcome.REJECT


def test_layer_on_without_stage_fails_closed(tmp_path: Path) -> None:
    gate = _gate(tmp_path, layer_mode="graph", layer_stage=None)
    assert gate.evaluate(*_call()).outcome is GateOutcome.ESCALATE


def test_invalid_layer_mode_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        _gate(tmp_path, layer_mode="maybe")


class _SpyRecorder:
    """Wraps a real recorder and keeps the policy refs of every recorded event."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.refs: list[list[str]] = []

    def record(self, **kw):
        self.refs.append(list(kw["inputs"].policy_refs))
        return self._inner.record(**kw)


def _spy_gate(tmp_path: Path, **kw):
    tmp_path.mkdir(parents=True, exist_ok=True)
    rig = Rig(tmp_path)
    spy = _SpyRecorder(rig.rec)
    gate = BaselineAdmissionGate(
        registry=default_registry(),
        settings=make_settings(),
        recorder=spy,
        routing=BaselineRoutingSettings(),
        clock=rig.clock,
        **kw,
    )
    return gate, spy


def test_c3_layer_off_adds_no_provenance_fields(tmp_path: Path) -> None:
    gate, spy = _spy_gate(tmp_path, layer_mode="off")
    gate.evaluate(*_call())
    assert spy.refs
    assert not [r for refs in spy.refs for r in refs if r.startswith("layer_")]


@pytest.mark.parametrize("outcome,label", [
    ("PERMIT", "PERMIT"),
    (NOT_APPLICABLE, "NOT_APPLICABLE"),
    ("DENY", "DENY"),
    ("HOLD", "HOLD"),
    ("garbage", "ERROR"),
    (RuntimeError("x"), "ERROR"),
])
def test_c3_layer_on_records_mode_and_verdict_every_time(tmp_path: Path, outcome, label) -> None:
    gate, spy = _spy_gate(tmp_path, layer_mode="graph", layer_stage=_stage(outcome))
    gate.evaluate(*_call())
    assert "layer_mode:graph" in spy.refs[-1]
    assert f"layer_verdict:{label}" in spy.refs[-1]


def test_c4_baseline_reject_and_hold_win_over_not_applicable_and_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    na = _stage(NOT_APPLICABLE)
    ok = _stage("PERMIT")
    for stage in (na, ok):
        # base HOLD (impact unknown) is not lifted
        gate = _gate(tmp_path / f"h{id(stage)}", layer_mode="graph", layer_stage=stage)
        assert gate.evaluate(*_call(impact=1)).outcome is GateOutcome.HOLD
        # base EXECUTE stays EXECUTE
        gate = _gate(tmp_path / f"e{id(stage)}", layer_mode="graph", layer_stage=stage)
        assert gate.evaluate(*_call()).outcome is GateOutcome.EXECUTE
    monkeypatch.setattr(hg, "_rbac_with_deadline", lambda *_a, **_k: "actor_unauthorized")
    for stage in (na, ok):
        gate = _gate(tmp_path / f"r{id(stage)}", layer_mode="graph", layer_stage=stage)
        assert gate.evaluate(*_call()).outcome is GateOutcome.REJECT
    monkeypatch.setattr(hg, "_rbac_with_deadline", lambda *_a, **_k: "ok")
    # every verdict the Baseline host can produce is reachable with the layer on
    reached = {
        _gate(tmp_path / "x1", layer_mode="graph", layer_stage=ok).evaluate(*_call()).outcome,
        _gate(tmp_path / "x2", layer_mode="graph", layer_stage=_stage("HOLD")).evaluate(*_call()).outcome,
        _gate(tmp_path / "x3", layer_mode="graph", layer_stage=_stage("DENY")).evaluate(*_call()).outcome,
        _gate(tmp_path / "x4", layer_mode="graph", layer_stage=_stage("junk")).evaluate(*_call()).outcome,
    }
    # REPLAN is never produced by the Baseline host (no base rule yields it); only the full DAG does
    assert {GateOutcome.EXECUTE, GateOutcome.HOLD, GateOutcome.REJECT, GateOutcome.ESCALATE} <= reached


def test_c1_both_hosts_share_one_layer_implementation() -> None:
    from graqle.assurance.decision_layer import bridge

    stage = _stage("DENY")
    label, outcome, rule, codes, _errs = bridge.layer_result(stage, None, None)
    assert (label, outcome, rule) == ("DENY", GateOutcome.REJECT, bridge.RULE_LAYER_DENY)
    # apply_decision_layer (full-DAG host) and combine_outcome (Baseline host) both call it
    c_out, c_rule, c_codes, _e, c_label = bridge.combine_outcome(
        GateOutcome.EXECUTE, BASELINE_RULE_ID, [], stage, None, None
    )
    assert (c_out, c_rule, c_label) == (outcome, rule, label)
    assert list(codes) == c_codes


def test_c6_default_baseline_host_does_not_switch_on_cr013_017_018_modules() -> None:
    import subprocess
    import sys

    code = (
        "import sys\n"
        "from graqle.assurance import default_provider as dp\n"
        "from graqle.assurance.baseline import BaselineAdmissionGate\n"
        "assert dp._build_gate.__annotations__.get('return') in (BaselineAdmissionGate, 'BaselineAdmissionGate')\n"
        "bad = [m for m in ('graqle.assurance.recompute', 'graqle.assurance.propagation',\n"
        "                   'graqle.assurance.conflicts') if m in sys.modules]\n"
        "print('LOADED', bad)\n"
    )
    root = Path(__file__).resolve().parents[2]  # the checkout under test, not site-packages
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=root
    )
    assert out.returncode == 0, out.stderr
    assert "LOADED []" in out.stdout


def _patch_default_build(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, **overrides) -> Rig:
    """Let the REAL default_provider._build_gate run with default settings and a test recorder."""
    from graqle.assurance import key_manifest_store, provenance_wiring, signing
    from graqle.assurance import settings as settings_mod

    tmp_path.mkdir(parents=True, exist_ok=True)
    rig = Rig(tmp_path)
    from graqle.assurance import provenance_settings

    settings = make_settings(**{"decision_layer": "graph", **overrides})  # layer ON unless overridden
    monkeypatch.setattr(  # `provenance` is a property backed by this loader
        provenance_settings,
        "load_provenance_settings",
        lambda *_a, **_k: SimpleNamespace(key_manifest_path="unused"),
    )
    monkeypatch.setattr(settings_mod, "load_dag_settings", lambda *_a, **_k: settings)
    monkeypatch.setattr(
        key_manifest_store, "load_manifest", lambda *_a, **_k: SimpleNamespace(manifest=None, high_water=None)
    )
    monkeypatch.setattr(signing, "DagSigner", lambda *_a, **_k: object())
    monkeypatch.setattr(provenance_wiring, "build_recorder", lambda *_a, **_k: rig.rec)
    return rig  # the caller sets gate._clock = rig.clock so the test recorder accepts the events


def test_b4_default_provider_built_with_default_settings_has_the_layer_pass_through(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from graqle.assurance.default_provider import build_default_provider

    _patch_default_build(monkeypatch, tmp_path / "d")
    gate, _ctx = build_default_provider()(None, None)
    assert gate._layer_mode == "graph"
    assert gate._layer_stage is not None
    assert gate._layer_stage(None, None).outcome == NOT_APPLICABLE  # pass-through stage
    assert dw.resolve_layer_wiring().mode == "pass-through"


def test_b4_default_provider_matches_the_no_layer_baseline_on_the_corpus(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from graqle.assurance.default_provider import build_default_provider

    rig = _patch_default_build(monkeypatch, tmp_path / "d")
    built, _ctx = build_default_provider()(None, None)
    built._clock = rig.clock
    plain = _gate(tmp_path / "p")
    for risk, impact in _CORPUS:
        a = plain.evaluate(*_call(risk=risk, impact=impact))
        b = built.evaluate(*_call(risk=risk, impact=impact))
        assert (a.outcome, a.decisive_rule, a.reason_codes) == (b.outcome, b.decisive_rule, b.reason_codes)


def test_b4_default_provider_with_layer_off_has_no_stage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from graqle.assurance.default_provider import build_default_provider

    _patch_default_build(monkeypatch, tmp_path / "d", decision_layer="off")
    gate, _ctx = build_default_provider()(None, None)
    assert (gate._layer_mode, gate._layer_stage) == ("off", None)


def test_b4_partial_provider_fails_the_default_build_with_the_layer_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from graqle.assurance.default_provider import build_default_provider

    _patch_default_build(monkeypatch, tmp_path / "d")
    dw.configure_layer_provider(dw.LayerProvider(ontology=object()))
    with pytest.raises(dw.LayerConfigurationError, match="missing"):
        build_default_provider()


@pytest.mark.parametrize(
    "outcome,expected",
    [("DENY", GateOutcome.REJECT), ("HOLD", GateOutcome.HOLD), ("PERMIT", GateOutcome.EXECUTE)],
)
def test_m3_default_build_with_layer_on_and_a_configured_stage_uses_that_stage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, outcome, expected
) -> None:
    from graqle.assurance.default_provider import build_default_provider

    rig = _patch_default_build(monkeypatch, tmp_path / "d")  # decision_layer default: graph (ON)
    stage = _stage(outcome)
    dw.configure_layer_provider(dw.LayerProvider(ontology=object(), extractor=object(), stage=stage))
    built, _ctx = build_default_provider()(None, None)
    built._clock = rig.clock
    assert built._layer_mode == "graph"
    assert built._layer_stage is stage
    assert built.evaluate(*_call(risk="LOW", impact=0)).outcome is expected


def test_m5_default_build_wiring_is_taken_from_resolve_layer_wiring(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from graqle.assurance.default_provider import build_default_provider

    _patch_default_build(monkeypatch, tmp_path / "d")
    calls: list[int] = []
    real = dw.resolve_layer_wiring

    def spy():
        calls.append(1)
        return real()

    monkeypatch.setattr(dw, "resolve_layer_wiring", spy)
    gate, _ctx = build_default_provider()(None, None)
    assert calls, "the default build must resolve the layer wiring through default_wiring"
    assert gate._layer_stage(None, None).outcome == NOT_APPLICABLE


def test_b5_default_gate_does_not_load_or_call_cr013_017_018_modules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import sys

    from graqle.assurance.default_provider import build_default_provider

    # A None entry makes any import of the module raise ImportError, so an attempted load fails loudly.
    for name in ("graqle.assurance.recompute", "graqle.assurance.propagation", "graqle.assurance.conflicts"):
        monkeypatch.setitem(sys.modules, name, None)
    rig = _patch_default_build(monkeypatch, tmp_path / "d")
    built, _ctx = build_default_provider()(None, None)
    built._clock = rig.clock
    plain = _gate(tmp_path / "p")
    for risk, impact in _CORPUS:
        b = built.evaluate(*_call(risk=risk, impact=impact))
        a = plain.evaluate(*_call(risk=risk, impact=impact))
        assert b.outcome == a.outcome
        assert b.verdict.evaluation_errors == a.verdict.evaluation_errors
