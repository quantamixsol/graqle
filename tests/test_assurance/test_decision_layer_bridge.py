"""DAG bridge behind the decision-layer switch. Synthetic fixtures only."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from graqle.assurance.gate import DagVerdict, DecisionAssuranceGate, ProjectionStageResult
from graqle.assurance.outcomes import GateOutcome

from ._gate_fakes import (
    CANDIDATE,
    FakeRouting,
    hg,
    make_components,
    make_ctx,
    make_gate,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class _Result:
    outcome: str


def _layer(outcome: str):
    return lambda _c, _x: _Result(outcome)


def _boom(*_a: Any) -> Any:
    raise RuntimeError("layer down")


def _gate(mode: str, layer: Any = None, **over: Any) -> DecisionAssuranceGate:
    return DecisionAssuranceGate(
        components=make_components(decision_layer=layer, **over),
        routing=FakeRouting(),
        max_retry_budget=2,
        config_version="cfg-test",
        clock=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc),
        decision_layer=mode,
    )


def _view(v: DagVerdict) -> dict:
    d = v.public_view()
    d.pop("verdict_id")
    return d


def _resolvable_failure(*_a: Any) -> ProjectionStageResult:
    return ProjectionStageResult(
        admitted=False, decision_score=0.2, calibration_stale=False, mandatory_na=False,
        reason_codes=("DAG-CV-005-BELOW_POLICY_THRESHOLD",),
    )


class _Replan:
    def on_replan(self, dv: DagVerdict, ctx: Any) -> DagVerdict:
        return dv


def test_switch_off_is_byte_identical_and_never_consults_layer() -> None:
    calls: list[int] = []

    def spy(*_a: Any) -> _Result:
        calls.append(1)
        return _Result("DENY")

    baseline = make_gate().evaluate(CANDIDATE, make_ctx())
    off = _gate("off", spy).evaluate(CANDIDATE, make_ctx())
    assert _view(off) == _view(baseline) and not calls


def test_switch_off_does_not_import_bridge() -> None:
    code = (
        "import sys, graqle.assurance.gate; "
        "from tests.test_assurance._gate_fakes import make_gate, make_ctx, CANDIDATE; "
        "make_gate().evaluate(CANDIDATE, make_ctx()); "
        "assert 'graqle.assurance.decision_layer.bridge' not in sys.modules"
    )
    env = {k: v for k, v in os.environ.items() if k != "GRAQLE_DAG_ENABLED"}
    subprocess.run([sys.executable, "-c", code], cwd=_REPO_ROOT, env=env, check=True)


def test_invalid_mode_is_rejected() -> None:
    with pytest.raises(ValueError):
        _gate("on")


def test_graph_permit_executes_end_to_end() -> None:
    v = _gate("graph", _layer("PERMIT")).evaluate(CANDIDATE, make_ctx())
    assert v.outcome is GateOutcome.EXECUTE


def test_graph_hold_propagates() -> None:
    v = _gate("graph", _layer("HOLD")).evaluate(CANDIDATE, make_ctx())
    assert v.outcome is GateOutcome.HOLD
    assert "DAG-TR-012-HOLD_EVIDENCE_INCOMPLETE" in v.reason_codes


def test_graph_deny_rejects() -> None:
    v = _gate("graph", _layer("DENY")).evaluate(CANDIDATE, make_ctx())
    assert v.outcome is GateOutcome.REJECT
    assert "DAG-TR-017-DECISION_LAYER_DENY" in v.reason_codes


def test_all_five_verdicts_reachable() -> None:
    seen = {
        _gate("graph", _layer("PERMIT")).evaluate(CANDIDATE, make_ctx()).outcome,
        _gate("graph", _layer("HOLD")).evaluate(CANDIDATE, make_ctx()).outcome,
        _gate("graph", _layer("DENY")).evaluate(CANDIDATE, make_ctx()).outcome,
        _gate("graph", _layer("PERMIT"), projection=_resolvable_failure, replan=_Replan())
        .evaluate(CANDIDATE, make_ctx()).outcome,
        _gate("graph", None).evaluate(CANDIDATE, make_ctx()).outcome,  # unwired -> ESCALATE
    }
    assert seen == set(GateOutcome)


def test_hard_gate_veto_wins_over_layer_permit() -> None:
    failing = lambda _c, _x: (hg("HG-01", passed=False, severity="CRITICAL"),)  # noqa: E731
    v = _gate("graph", _layer("PERMIT"), hard_gates=failing).evaluate(CANDIDATE, make_ctx())
    assert v.outcome is GateOutcome.REJECT
    assert v.decisive_rule in ("DAG-RT-01", "DAG-RT-02")  # a base row, never a layer row


def test_layer_hold_does_not_weaken_base_escalate() -> None:
    v = _gate("graph", _layer("HOLD"), may_automate=lambda _a, _t: False).evaluate(
        CANDIDATE, make_ctx()
    )
    assert v.outcome is GateOutcome.ESCALATE


def test_layer_hold_overrides_base_replan() -> None:
    v = _gate("graph", _layer("HOLD"), projection=_resolvable_failure, replan=_Replan()).evaluate(
        CANDIDATE, make_ctx()
    )
    assert v.outcome is GateOutcome.HOLD


@pytest.mark.parametrize("layer", [_boom, lambda _c, _x: _Result("MAYBE"), lambda _c, _x: None])
def test_layer_failure_or_garbage_escalates(layer: Any) -> None:
    v = _gate("graph", layer).evaluate(CANDIDATE, make_ctx())
    assert v.outcome is GateOutcome.ESCALATE
    assert v.verdict.evaluation_errors


def test_make_layer_stage_end_to_end() -> None:
    from graqle.assurance.decision_layer.bridge import make_layer_stage
    from graqle.assurance.decision_layer.schema import (
        OntologyProvider,
        RuleNode,
        SourceSpan,
        TypedRecord,
    )
    from graqle.assurance.decision_layer.solver import OperatorSemantics

    class Onto(OntologyProvider):
        def record_kinds(self):
            return {"thing": frozenset({"a"})}

        def operators(self):
            return frozenset({"truthy"})

        def authority_kinds(self):
            return frozenset()

    class Sem(OperatorSemantics):
        def evaluate(self, operator, values, threshold):
            return bool(values[0])

    def records(_c: Any, _x: Any):
        return []  # fact "t1.a" absent -> undetermined, enumerated over the domain

    rules = [RuleNode("r1", "truthy", ("t1.a",))]
    held = make_layer_stage(
        goals=["r1"], rules=rules, semantics=Sem(), ontology=Onto(),
        domains={"t1.a": [True, False]}, max_solves=8, records_for=records,
    )
    assert _gate("graph", held).evaluate(CANDIDATE, make_ctx()).outcome is GateOutcome.HOLD
    permitted = make_layer_stage(
        goals=["r1"], rules=rules, semantics=Sem(), ontology=Onto(),
        domains={"t1.a": [True]}, max_solves=8, records_for=records,
    )
    assert _gate("graph", permitted).evaluate(CANDIDATE, make_ctx()).outcome is GateOutcome.EXECUTE
    assert SourceSpan and TypedRecord  # imported to pin the schema names this bridge relies on


def test_settings_default_graph_and_config_version_unchanged_when_off() -> None:
    from graqle.assurance.settings import DagSettings, config_version

    assert DagSettings().decision_layer == "graph"  # DAG-WIRE-01: default ON
    off = DagSettings(decision_layer="off")
    graph = DagSettings(decision_layer="graph")
    assert config_version(off) != config_version(graph)
    assert "decision_layer" not in __import__(
        "graqle.assurance.settings", fromlist=["_config_version_payload"]
    )._config_version_payload(off)
