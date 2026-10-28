"""CR-019 AC-3, AC-4 — retrieval metrics against hand-computed values on synthetic graphs."""

from __future__ import annotations

import math

import networkx as nx
import pytest

from graqle.benchmarks.dag.metrics import (
    evidence_precision,
    family_mean,
    mrr,
    ndcg_at_k,
    path_completeness,
    percentiles,
    precision_at_k,
    recall_at_k,
    score_question,
    unsupported_claim_rate,
)

L2 = math.log2
GOLD = {"a", "b", "c"}

# (name, gold, ranked, k, recall, precision, mrr, ndcg) — computed by hand
FIXTURES = [
    ("empty ranked list", GOLD, [], 3, 0.0, 0.0, 0.0, 0.0),
    ("perfect top-k", GOLD, ["a", "b", "c"], 3, 1.0, 1.0, 1.0, 1.0),
    (
        "gold subset of ranked",
        GOLD,
        ["x", "a", "y", "b", "c"],
        5,
        1.0,
        0.6,
        0.5,
        (1 / L2(3) + 1 / L2(5) + 1 / L2(6)) / (1 + 1 / L2(3) + 1 / L2(4)),
    ),
    ("ranked subset of gold", GOLD, ["b"], 3, 1 / 3, 1 / 3, 1.0, 1.0 / (1 + 1 / L2(3) + 1 / L2(4))),
    (
        "k beyond ranked length",
        GOLD,
        ["a", "x"],
        10,
        1 / 3,
        0.1,
        1.0,
        1.0 / (1 + 1 / L2(3) + 1 / L2(4)),
    ),
    ("no hit", GOLD, ["x", "y", "z"], 3, 0.0, 0.0, 0.0, 0.0),
    (
        "hit at rank 3 only",
        GOLD,
        ["x", "y", "c"],
        3,
        1 / 3,
        1 / 3,
        1 / 3,
        (1 / L2(4)) / (1 + 1 / L2(3) + 1 / L2(4)),
    ),
    ("single gold, hit first", {"a"}, ["a", "x"], 2, 1.0, 0.5, 1.0, 1.0),
    ("single gold, cut off by k", {"a"}, ["x", "a"], 1, 0.0, 0.0, 0.5, 0.0),
    (
        "duplicate retrieval counts once",
        GOLD,
        ["a", "a", "b"],
        3,
        2 / 3,
        2 / 3,
        1.0,
        (1 + 1 / L2(4)) / (1 + 1 / L2(3) + 1 / L2(4)),
    ),
]


@pytest.mark.parametrize(
    ("gold", "ranked", "k", "rec", "prec", "rr", "ndcg"),
    [f[1:] for f in FIXTURES],
    ids=[f[0] for f in FIXTURES],
)
def test_metrics_match_hand_computation(gold, ranked, k, rec, prec, rr, ndcg) -> None:  # type: ignore[no-untyped-def]
    assert recall_at_k(gold, ranked, k) == pytest.approx(rec, abs=1e-12)
    assert precision_at_k(gold, ranked, k) == pytest.approx(prec, abs=1e-12)
    assert mrr(gold, ranked) == pytest.approx(rr, abs=1e-12)
    assert ndcg_at_k(gold, ranked, k) == pytest.approx(ndcg, abs=1e-12)


@pytest.mark.parametrize("fn", [recall_at_k, precision_at_k, ndcg_at_k])
def test_empty_gold_raises_never_scores_zero(fn) -> None:  # type: ignore[no-untyped-def]  # AC-4
    with pytest.raises(ValueError, match="excluded"):
        fn(set(), ["a"], 3)


@pytest.mark.parametrize("fn", [mrr, evidence_precision])
def test_empty_gold_raises_for_rank_metrics(fn) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValueError, match="excluded"):
        fn(set(), ["a"])


def test_k_must_be_positive() -> None:
    with pytest.raises(ValueError, match="k must be"):
        recall_at_k(GOLD, ["a"], 0)


def test_evidence_precision() -> None:
    assert evidence_precision(GOLD, ["a", "x", "a"]) == pytest.approx(0.5)
    assert math.isnan(evidence_precision(GOLD, []))


def _kg() -> nx.Graph:
    g = nx.Graph()
    g.add_edges_from([("a", "b"), ("b", "c"), ("c", "d")])
    return g


def test_path_completeness_counts_activated_existing_edges() -> None:
    gold_edges = {("a", "b"), ("b", "c")}
    assert path_completeness(gold_edges, ["a", "b", "c"], _kg()) == 1.0
    assert path_completeness(gold_edges, ["a", "b"], _kg()) == 0.5
    assert path_completeness({("a", "c")}, ["a", "c"], _kg()) == 0.0  # not a KG edge


def test_path_completeness_is_nan_for_single_hop_and_excluded_from_means() -> None:  # AC-3
    single_hop = path_completeness(set(), ["a"], _kg())
    assert math.isnan(single_hop)
    assert family_mean([1.0, single_hop, 0.5]) == pytest.approx(0.75)
    assert math.isnan(family_mean([single_hop]))


def test_score_question_bundles_everything() -> None:
    s = score_question(GOLD, ["a", "x", "b"], [1, 3], gold_edges={("a", "b")}, kg=_kg())
    assert s.recall_at_k == {1: pytest.approx(1 / 3), 3: pytest.approx(2 / 3)}
    assert s.path_completeness == 1.0 and s.n_gold == 3 and s.n_retrieved == 3
    assert set(s.to_dict()) >= {"recall_at_k", "mrr", "path_completeness"}
    assert math.isnan(score_question(GOLD, ["a"], [1]).path_completeness)
    with pytest.raises(ValueError, match="needs the KG"):
        score_question(GOLD, ["a"], [1], gold_edges={("a", "b")})


class TestUnsupportedClaims:
    PASSAGES = ["The AI Act entered into force in August 2024."]

    def test_supported_by_passage_overlap(self) -> None:
        answer = "The AI Act entered into force in August 2024."
        assert unsupported_claim_rate(answer, self.PASSAGES, [], tau=0.8) == 0.0

    def test_unsupported_sentence_counted(self) -> None:
        answer = "The AI Act entered into force in August 2024. Penalties reach ten billion."
        assert unsupported_claim_rate(answer, self.PASSAGES, [], tau=0.8) == 0.5

    def test_key_entity_supports(self) -> None:
        answer = "Article 13 covers transparency."
        assert unsupported_claim_rate(answer, [], ["Article 13"], tau=0.8) == 0.0

    def test_empty_answer_makes_no_claims(self) -> None:
        assert unsupported_claim_rate("", self.PASSAGES, [], tau=0.8) == 0.0

    @pytest.mark.parametrize("tau", [0.0, -0.1, 1.5])
    def test_tau_bounds(self, tau: float) -> None:
        with pytest.raises(ValueError, match="tau"):
            unsupported_claim_rate("x.", self.PASSAGES, [], tau=tau)


def test_percentiles() -> None:
    p = percentiles([10, 20, 30, 40, 50])
    assert p == {"p50": 30.0, "p95": pytest.approx(48.0), "max": 50}
    assert all(math.isnan(v) for v in percentiles([]).values())
