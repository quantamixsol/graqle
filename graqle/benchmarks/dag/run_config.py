"""DAG-2026 fairness-enforcing run configuration (CR-019 §2.2, §4.1, PR-019b).

One :class:`RunConfig` covers every arm of one experiment run. Because every
arm reads the same instance, the fair-comparison invariants Inv-F1..F5
(identical corpus, question set, answer model, evidence budget and label
version across arms) hold BY CONSTRUCTION -- there is no per-arm config that
could diverge. ``__post_init__`` still rejects malformed configs (duplicate or
unknown arm ids, a non-positive evidence budget) rather than silently
normalising them (§2.2: "A run ... is REJECTED ... never silently
normalised.").
"""

from __future__ import annotations

# -- graqle:intelligence --
# module: graqle.benchmarks.dag.run_config
# risk: LOW (impact radius: 0 existing callers -- CR-019d's runners.py consumes it)
# dependencies: hashlib, dataclasses, graqle.governance.tamper_evidence.canonicalize.canon
# constraints: no scoring-weight or threshold literals (CR-019 AC-21)
# -- /graqle:intelligence --
import hashlib
from dataclasses import asdict, dataclass

from graqle.governance.tamper_evidence.canonicalize import canon

__all__ = [
    "ARM_IDS",
    "RunConfig",
    "RunConfigError",
]

#: The six retrieval arms this harness fairly compares (CR-019 §4.2).
ARM_IDS: tuple[str, ...] = (
    "vector_only",
    "long_context",
    "graph_first",
    "hybrid",
    "deterministic_query",
    "bm25",
)

#: Experiments this harness runs (charter §11 E1..E8).
_EXPERIMENTS: tuple[str, ...] = ("E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8")


class RunConfigError(ValueError):
    """A RunConfig failed a CR-019 §2.2 fairness invariant or structural check."""


def _record(self: "RunConfig") -> dict[str, object]:
    """``asdict(self)`` with ``arms`` as a list so :func:`canon` accepts it.

    Every RunConfig field is a flat str/int/float/bool/None, except ``arms``
    (a flat tuple of strings) -- ``canon`` accepts dict/list but not tuple.
    No recursion is needed because no field nests; if a future field
    introduces a type ``canon`` cannot canonicalize, ``canon`` itself raises
    rather than this silently coercing an unanticipated shape.
    """
    record = asdict(self)
    record["arms"] = list(record["arms"])
    return record


@dataclass(frozen=True)
class RunConfig:
    """Fairness-enforcing configuration for one DAG-2026 experiment run.

    Attributes mirror CR-019 §4.1 exactly. ``run_id()`` is the canonical
    content hash used to bind every reported figure to the run that produced
    it (§4.4 ``LedgerEntry.run_id``).
    """

    experiment: str
    arms: tuple[str, ...]
    corpus_sha256: str
    question_set_sha256: str
    labels_version: str
    answer_model_id: str
    answer_temperature: float
    answer_max_tokens: int
    evidence_budget_tokens: int
    sampling_seed: int
    sdk_version: str
    backend_seed: int | None = None
    git_commit: str | None = None
    dag_enabled: bool = False
    assurance_config_id: str | None = None
    holdout_domain: str | None = None

    def __post_init__(self) -> None:
        if self.experiment not in _EXPERIMENTS:
            raise RunConfigError(
                f"unknown experiment {self.experiment!r}; must be one of {_EXPERIMENTS}"
            )
        if not self.arms:
            raise RunConfigError("RunConfig requires at least one arm")
        if len(set(self.arms)) != len(self.arms):
            raise RunConfigError(f"duplicate arm in {self.arms!r}")
        unknown = [a for a in self.arms if a not in ARM_IDS]
        if unknown:
            raise RunConfigError(f"unknown arm id(s) {unknown!r}; must be one of {ARM_IDS}")
        if self.evidence_budget_tokens <= 0:
            raise RunConfigError("evidence_budget_tokens must be > 0 (Inv-F4)")
        if self.answer_max_tokens <= 0:
            raise RunConfigError("answer_max_tokens must be > 0")
        if not 0.0 <= self.answer_temperature <= 2.0:
            raise RunConfigError("answer_temperature must be in [0.0, 2.0]")

    def run_id(self) -> str:
        """SHA-256 of the canonical record, truncated to 24 hex chars (§4.1).

        24 hex chars = 96 bits; collision probability is negligible at the
        run volumes this harness produces (far under the ~2**48 runs a
        birthday-bound collision would need).
        """
        return hashlib.sha256(canon(_record(self))).hexdigest()[:24]
