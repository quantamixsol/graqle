"""CR-019 PR-019b -- RunConfig fairness invariants and run_id (§2.2, §4.1)."""

from __future__ import annotations

import pytest

from graqle.benchmarks.dag.run_config import ARM_IDS, RunConfig, RunConfigError


def _kwargs(**overrides: object) -> dict:
    base = dict(
        experiment="E1",
        arms=("graph_first", "bm25"),
        corpus_sha256="corpus-sha",
        question_set_sha256="q-sha",
        labels_version="labels-sha",
        answer_model_id="model-slot-a",
        answer_temperature=0.0,
        answer_max_tokens=256,
        evidence_budget_tokens=512,
        sampling_seed=42,
        sdk_version="0.84.0",
    )
    base.update(overrides)
    return base


def test_run_id_is_deterministic_and_order_independent_construction() -> None:
    a = RunConfig(**_kwargs())
    b = RunConfig(**_kwargs())
    assert a.run_id() == b.run_id()
    assert len(a.run_id()) == 24
    int(a.run_id(), 16)  # must be hex


def test_run_id_changes_when_any_field_changes() -> None:
    base = RunConfig(**_kwargs()).run_id()
    assert RunConfig(**_kwargs(sampling_seed=43)).run_id() != base
    assert RunConfig(**_kwargs(arms=("bm25",))).run_id() != base
    assert RunConfig(**_kwargs(holdout_domain="fin")).run_id() != base


def test_duplicate_arm_rejected_not_normalised() -> None:
    with pytest.raises(RunConfigError, match="duplicate arm"):
        RunConfig(**_kwargs(arms=("bm25", "bm25")))


def test_unknown_arm_rejected() -> None:
    with pytest.raises(RunConfigError, match="unknown arm"):
        RunConfig(**_kwargs(arms=("not-a-real-arm",)))


def test_empty_arms_rejected() -> None:
    with pytest.raises(RunConfigError):
        RunConfig(**_kwargs(arms=()))


def test_unknown_experiment_rejected() -> None:
    with pytest.raises(RunConfigError, match="unknown experiment"):
        RunConfig(**_kwargs(experiment="E99"))


def test_non_positive_evidence_budget_rejected() -> None:
    with pytest.raises(RunConfigError, match="evidence_budget_tokens"):
        RunConfig(**_kwargs(evidence_budget_tokens=0))


def test_non_positive_answer_max_tokens_rejected() -> None:
    with pytest.raises(RunConfigError, match="answer_max_tokens"):
        RunConfig(**_kwargs(answer_max_tokens=0))


def test_answer_temperature_out_of_bounds_rejected() -> None:
    with pytest.raises(RunConfigError, match="answer_temperature"):
        RunConfig(**_kwargs(answer_temperature=2.1))
    with pytest.raises(RunConfigError, match="answer_temperature"):
        RunConfig(**_kwargs(answer_temperature=-0.1))
    assert RunConfig(**_kwargs(answer_temperature=2.0)).answer_temperature == 2.0


def test_run_id_record_has_arms_as_a_list_not_a_tuple() -> None:
    from graqle.benchmarks.dag.run_config import _record

    cfg = RunConfig(**_kwargs())
    assert _record(cfg)["arms"] == ["graph_first", "bm25"]
    assert isinstance(_record(cfg)["arms"], list)


def test_run_id_is_stable_under_key_reordering() -> None:  # AC-5
    import hashlib

    from graqle.benchmarks.dag.run_config import _record
    from graqle.governance.tamper_evidence.canonicalize import canon

    record = _record(RunConfig(**_kwargs()))
    reordered = dict(reversed(list(record.items())))
    assert list(record.keys()) != list(reordered.keys())  # sanity: reversal actually changed key order
    assert hashlib.sha256(canon(record)).hexdigest() == hashlib.sha256(canon(reordered)).hexdigest()


def test_arm_ids_are_the_six_charter_arms() -> None:
    assert ARM_IDS == (
        "vector_only",
        "long_context",
        "graph_first",
        "hybrid",
        "deterministic_query",
        "bm25",
    )
