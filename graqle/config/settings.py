"""GraQle configuration system — Pydantic settings + YAML loading."""

# ── graqle:intelligence ──
# module: graqle.config.settings
# risk: HIGH (impact radius: 12 modules)
# consumers: sdk_self_audit, governance_example, benchmark_runner, run_multigov_v2, run_multigov_v3 +7 more
# dependencies: __future__, logging, os, pathlib, typing +2 more
# constraints: none
# ── /graqle:intelligence ──

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, ClassVar, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from graqle.config.attestation_config import AttestationConfig

logger = logging.getLogger("graqle.config")


class ModelConfig(BaseModel):
    """Model backend configuration."""

    backend: str = "local"
    model: str = "Qwen/Qwen2.5-0.5B-Instruct"
    quantization: str = "none"
    device: str = "auto"
    max_concurrent_adapters: int = 16
    api_key: str | None = None
    region: str | None = None  # AWS region (e.g. us-east-1, eu-west-1). Only used by Bedrock backend.
    host: str | None = None  # Ollama/vLLM host URL. Only used by local backends.
    endpoint: str | None = None  # Custom endpoint URL. Used by custom/self-hosted providers.


class GraphConfig(BaseModel):
    """Graph connector configuration.

    DEPRECATION (Phase 3): Setting connector to 'neo4j' or 'neptune' here
    is deprecated. Use the new 'backends:' section instead. The connector
    field will be removed in a future release. See ADR for migration guide.
    """

    connector: str = "networkx"
    path: str | None = None  # JSON graph file path (default: graqle.json)
    uri: str | None = None
    username: str | None = None
    password: str | None = None
    database: str | None = None
    # Neo4j vector search settings
    vector_index_name: str = "cogni_chunk_embedding_index"
    embedding_dimension: int = 1024
    embedding_model: str = "amazon.titan-embed-text-v2:0"
    # CR-DOG-04: when True, Graqle.from_neo4j() skips the eager
    # connector.load_chunks() call that otherwise populates
    # node.properties["chunks"] for every node at boot. Intended for
    # long-lived Neo4j-backed MCP/reasoning servers using chunk-level
    # semantic activation (CypherActivation queries the Neo4j vector index
    # directly and does not read node.properties["chunks"]); callers that
    # need chunk text in-process (graq rebuild, graq grow, local JSON
    # graphs) should leave this False. Default False = current eager
    # behaviour, byte-identical.
    lazy_chunks: bool = False
    # CR-DOG-05: when True, Graqle.from_neo4j() leaves the legacy raw
    # `embedding` node property out of the resident topology (it dominates
    # residual memory after lazy_chunks) and restores it per node on demand
    # via Graqle.fetch_embeddings_transient(). Default False = current
    # behaviour, byte-identical.
    lazy_topology: bool = False


class Neo4jBackendConfig(BaseModel):
    """Tier 1A — Neo4j local projection backend."""

    enabled: bool = False
    uri: str = "bolt://localhost:7687"
    username: str = "neo4j"
    database: str = "neo4j"
    mirror_writes: bool = True  # auto-mirror Tier 0 changes to Neo4j
    vector_index_name: str = "cogni_chunk_embedding_index"
    embedding_dimension: int = 1024


class NeptuneBackendConfig(BaseModel):
    """Tier 1B — Neptune hosted projection backend."""

    enabled: bool = False
    endpoint: str = ""
    region: str = "eu-central-1"
    mirror_writes: bool = True  # auto-mirror Tier 0 changes to Neptune


class BackendsConfig(BaseModel):
    """Storage tier backends (Tier 1 projections).

    Tier 0 (graqle.json) is always the single source of truth.
    These backends are opt-in projections, never primary.

    Precedence rule (Phase 3 migration):
      In the current release, ``graph.connector`` drives runtime connector
      choice (read by from_neo4j/to_neo4j). The ``backends:`` section is a
      forward-looking schema that will become the primary config in a future
      release. If both ``graph.connector: neo4j`` AND ``backends.neo4j.enabled:
      true`` are set, the deprecation warning fires for ``graph.connector``
      and ``backends`` is ignored at runtime until the migration is complete.
    """

    neo4j: Neo4jBackendConfig = Field(default_factory=Neo4jBackendConfig)
    neptune: NeptuneBackendConfig = Field(default_factory=NeptuneBackendConfig)


class EmbeddingsConfig(BaseModel):
    """Embedding engine configuration.

    Controls which embedding backend is used for chunk scoring,
    activation, and semantic search. Users should choose the best
    embedding model available to maximize reasoning quality.

    Backends:
        - "local": sentence-transformers (free, local, 384-dim default)
        - "bedrock": Amazon Bedrock Titan V2 (production, 1024-dim)
        - "simple": hash-based fallback (zero deps, 128-dim, lowest quality)
    """

    backend: str = "local"  # "local", "bedrock", "simple"
    model: str = "sentence-transformers/all-MiniLM-L6-v2"
    region: str | None = None  # AWS region for Bedrock
    dimension: int = 0  # 0 = auto (384 for local, 1024 for bedrock, 128 for simple)


# ─── v0.62.3 structural fix (SPEC-v0623-activation-schema.md) ─────────────
# Legacy `strategy:` overloaded backend-selection and ranking-algorithm.
# v0.62.3 splits into `ranking:` (semantic|degree|none); backend is inferred
# from graph.connector. Old field names still parse via the validator below.
STRATEGY_TO_RANKING: dict[str, str] = {
    "chunk": "semantic",
    "top_k": "degree",
    "full": "none",
    "pcst": "semantic",   # pcst is a semantic variant
    "manual": "none",     # manual = caller passes node_ids; behaves like none for dispatch
}
RANKING_TO_LEGACY_STRATEGY: dict[str, str] = {
    "semantic": "chunk",
    "degree": "top_k",
    "none": "full",
}
VALID_RANKINGS: frozenset[str] = frozenset({"semantic", "degree", "none"})


class ActivationConfig(BaseModel):
    """Subgraph activation configuration.

    v0.62.3: `strategy:` is now split into `ranking:` (ranking algorithm —
    semantic | degree | none). Backend is derived from `graph.connector`.
    See docs/migration_v0623.md and .gsm/decisions/SPEC-v0623-activation-schema.md.

    Old field names (`strategy:`, `top_k:`) still parse with a single
    consolidated DeprecationWarning. Will be removed in v0.65.
    """

    # New schema (v0.62.3+)
    ranking: str = Field(
        default="semantic",
        description="Ranking algorithm: semantic (embedding) | degree (graph topology) | none (return all)",
    )
    max_nodes: int = Field(
        default=50,
        ge=1,
        description="Maximum number of nodes to activate per query",
    )

    # Legacy aliases (v0.62.3 deprecation, removed in v0.65). Stored on the
    # model so programmatic setters from benchmarks still work; promoted into
    # `ranking` / `max_nodes` by the validator below.
    strategy: str | None = None
    top_k: int | None = None

    # Unchanged
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_engine: str = ""  # deprecated — use top-level embeddings section
    pcst_pruning: str = "strong"
    prize_scaling: float = 1.0
    cost_scaling: float = 1.0
    skill_aware: bool = True  # Boost nodes whose skills match query keywords

    # validate_assignment=True so `config.activation.strategy = "pcst"` from
    # benchmarks/* still triggers the legacy-promotion validator on each set.
    model_config = {"validate_assignment": True}

    @model_validator(mode="after")
    def _promote_legacy_activation_schema(self) -> ActivationConfig:
        """v0.62.3: promote legacy `strategy:` / `top_k:` into new fields.

        Conflict-resolution table is documented in SPEC-v0623-activation-schema.md §2.7.
        Single consolidated DeprecationWarning per config load (not per field) so users
        see OLD/NEW side-by-side once.
        """
        import warnings

        if self.ranking not in VALID_RANKINGS:
            raise ValueError(
                f"activation.ranking={self.ranking!r} is invalid. "
                f"Valid values: {sorted(VALID_RANKINGS)}"
            )

        legacy_strategy = self.strategy
        legacy_top_k = self.top_k

        if legacy_strategy is None and legacy_top_k is None:
            return self  # pure new schema, no migration needed

        # Detect which NEW fields the user explicitly provided. Pydantic v2's
        # model_fields_set tracks exactly this — distinguishes "user passed
        # ranking='semantic'" from "user left ranking at default". Falls back
        # to value-equality if model_fields_set is missing (older Pydantic).
        explicitly_set = getattr(self, "model_fields_set", set())
        ranking_explicit = "ranking" in explicitly_set
        max_nodes_explicit = "max_nodes" in explicitly_set

        # --- Promote `strategy:` -> `ranking:` ---
        promoted_ranking: str | None = None
        unknown_strategy = False
        if legacy_strategy is not None:
            if legacy_strategy in STRATEGY_TO_RANKING:
                promoted_ranking = STRATEGY_TO_RANKING[legacy_strategy]
            else:
                # Unknown legacy strategy value — pass through (some benchmarks use
                # custom names). Default to semantic so we don't change runtime behaviour.
                unknown_strategy = True
                promoted_ranking = "semantic"

            if not ranking_explicit:
                # User left ranking at default → promote legacy strategy
                if promoted_ranking != self.ranking:
                    object.__setattr__(self, "ranking", promoted_ranking)
            elif self.ranking != promoted_ranking:
                # User set BOTH old strategy AND new ranking, and they conflict.
                # New explicit value wins; emit a conflict warning so user notices.
                warnings.warn(
                    f"GRAQLE_ACTIVATION_CONFLICT: activation.strategy={legacy_strategy!r} "
                    f"and activation.ranking={self.ranking!r} disagree. "
                    f"Using new value ranking={self.ranking!r}. Remove the old "
                    f"`strategy:` field to silence this warning.",
                    DeprecationWarning,
                    stacklevel=2,
                )

        # --- Promote `top_k:` -> `max_nodes:` ---
        if legacy_top_k is not None:
            if legacy_top_k < 1:
                raise ValueError(
                    f"activation.top_k={legacy_top_k} is invalid; must be >= 1"
                )
            if not max_nodes_explicit:
                # User left max_nodes at default → promote legacy top_k
                if legacy_top_k != self.max_nodes:
                    object.__setattr__(self, "max_nodes", legacy_top_k)
            elif self.max_nodes != legacy_top_k:
                warnings.warn(
                    f"GRAQLE_ACTIVATION_CONFLICT: activation.top_k={legacy_top_k} "
                    f"and activation.max_nodes={self.max_nodes} disagree. "
                    f"Using new value max_nodes={self.max_nodes}. Remove the old "
                    f"`top_k:` field to silence this warning.",
                    DeprecationWarning,
                    stacklevel=2,
                )

        # --- Single consolidated migration warning (skip if only no-op default values) ---
        non_default_legacy = (
            (legacy_strategy is not None and legacy_strategy != "chunk")
            or (legacy_top_k is not None and legacy_top_k != 50)
        )
        if non_default_legacy:
            warnings.warn(
                "GRAQLE_LEGACY_ACTIVATION_SCHEMA: your graqle.yaml uses the old "
                "activation schema. The fields still work but will be removed in v0.65. "
                f"Migration:\n"
                f"  OLD:                   NEW:\n"
                f"  activation:            activation:\n"
                f"    strategy: {legacy_strategy!r}{'  ' * max(1, 20-len(repr(legacy_strategy)))}ranking: {self.ranking!r}\n"
                f"    top_k: {legacy_top_k}{'  ' * max(1, 20-len(str(legacy_top_k)))}max_nodes: {self.max_nodes}\n"
                f"See: docs/migration_v0623.md",
                DeprecationWarning,
                stacklevel=2,
            )

        if unknown_strategy:
            warnings.warn(
                f"GRAQLE_UNKNOWN_STRATEGY: activation.strategy={legacy_strategy!r} "
                f"is not in the known migration mapping {sorted(STRATEGY_TO_RANKING.keys())}. "
                f"Defaulted to ranking='semantic'. If this is a custom strategy, "
                f"migrate to ranking= explicitly.",
                DeprecationWarning,
                stacklevel=2,
            )

        return self


class SkillConfig(BaseModel):
    """Skill assignment configuration."""

    mode: str = "auto"  # "auto" (type-first + semantic fallback), "type_only", "semantic", "hybrid"
    max_per_node: int = 5
    domains: list[str] = []  # Empty = auto-discover all registered domains
    use_titan: bool = True  # Prefer Titan V2 for semantic matching


class OrchestrationConfig(BaseModel):
    """Message passing orchestration configuration."""

    max_rounds: int = 5
    min_rounds: int = 2
    convergence_threshold: float = 0.95
    aggregation: str = "weighted_synthesis"
    async_mode: bool = False
    confidence_threshold: float = 0.8
    # Layer 2: Continuation loop for truncated responses
    max_continuations: int = 3
    continuation_overlap_lines: int = 15

    # ── CR-007: token economics ceilings ────────────────────────────
    # Tuned 2026-05-13 to cap input-token blow-up on dense graphs after
    # empirical profiling showed 198K input tokens per graq_reason call
    # (50 nodes x 2 rounds x ~2K tokens of evidence + neighbor context).
    # All numbers are upper bounds; smaller graphs naturally stay below.
    # EU AI Act: governance/audit/trace paths preserved verbatim — these
    # are pure cost guards, no removal of logging or evidence trail.

    # Hard ceiling on per-node Supporting Evidence block (chars). Applied
    # AFTER the optional top-3 embedding filter so the final prompt evidence
    # is never larger than this regardless of embedding availability.
    # Bound: 100..200000 (lower would starve reasoning; upper matches
    # extreme single-document tools without exceeding any LLM context).
    evidence_hard_ceiling: int = Field(default=4000, ge=100, le=200_000)

    # Last-resort cap on the full per-node reasoning prompt (chars). When a
    # prompt exceeds this, evidence + context are truncated symmetrically
    # while preserving the system block, label/description, and query.
    # Bound: 500..400000.
    prompt_hard_cap: int = Field(default=10000, ge=500, le=400_000)

    # Top-K neighbor messages to forward in _exchange_round. Higher = more
    # collaboration, more cost; lower = faster convergence on cheap graphs.
    # Ranking falls back to insertion order when no edge weights available.
    # Bound: 1..200 (200 covers worst-case hub nodes on dense graphs).
    top_k_neighbors: int = Field(default=8, ge=1, le=200)

    # Absolute ceiling on LLM calls per graq_reason invocation. Halts after
    # the current round when reached; never aborts mid-round. Generous
    # default (60) for max_nodes=50 + max_rounds=2 with synthesis.
    # Bound: 1..1000.
    max_llm_calls: int = Field(default=60, ge=1, le=1000)

    # Hierarchical between-round synthesis (CR-007b). When True, between
    # rounds the orchestrator summarises each community of nodes into one
    # message instead of forwarding every neighbor's full reply. Default
    # False — feature-flagged for opt-in until empirical comparison done.
    hierarchical_synthesis: bool = False
    hierarchical_summary_max_chars: int = Field(
        default=1500, ge=200, le=50_000,
    )  # ~375 tokens per community summary


class ObserverConfig(BaseModel):
    """MasterObserver configuration.

    v0.12: Observer is enabled by default. It runs at zero cost
    (rule-based, no LLM calls) and provides valuable transparency.
    Disable explicitly with ``enabled: false`` if you want to suppress.
    """

    enabled: bool = True
    report_per_round: bool = False
    detect_conflicts: bool = True
    detect_patterns: bool = True
    detect_anomalies: bool = True
    use_llm_analysis: bool = False
    backend: str | None = None  # named model profile for observer


class CostConfig(BaseModel):
    """Cost control configuration."""

    budget_per_query: float = 0.15  # $0.15 — sufficient for 50 nodes on multi-repo graphs
    prefer_local: bool = True
    fallback_to_api: bool = True

    # Dynamic budget ceiling (v0.10.3)
    # After budget is hit, each subsequent round has P(continue) = base * decay^k
    # where k = rounds since budget was first exceeded.
    # This allows convergence without hard cutoff while preventing runaway cost.
    dynamic_ceiling: bool = True
    continuation_base_prob: float = 0.85  # P(continue) on the first round over budget
    continuation_decay: float = 0.6  # multiplicative decay per additional round
    hard_ceiling_multiplier: float = 3.0  # absolute max: never exceed N * budget


class ReformulatorConfig(BaseModel):
    """Query reformulation configuration .

    Controls whether and how queries are enhanced before PCST activation.

    Modes:
        - "auto": Detect AI tool environment and use context if available,
                  otherwise fall back to LLM mode if a backend is set.
        - "ai_tool": Force AI tool mode (expect context from Claude Code etc.)
        - "llm": Use a backend model call to reformulate (standalone usage)
        - "off": Disable reformulation entirely (raw query pass-through)
    """

    enabled: bool = True
    mode: str = "auto"  # "auto", "ai_tool", "llm", "off"
    llm_backend: str | None = None  # named model profile for LLM reformulation
    graph_summary: str = ""  # brief KG description to help LLM mode


class RoutingRuleConfig(BaseModel):
    """A single task-to-provider routing rule."""

    task: str
    provider: str
    model: str | None = None
    reason: str = ""
    region: str | None = None
    profile: str | None = None

    @model_validator(mode="after")
    def require_bedrock_fields(self) -> RoutingRuleConfig:
        """Bedrock routing rules must specify region and profile.

        FB-006: without these fields, Bedrock routing silently routes to the
        wrong AWS account with no error. Fail at config load time, not at
        runtime when it's too late to catch.
        """
        if self.provider == "bedrock":
            if not self.region:
                raise ValueError(
                    f"Bedrock routing rule for task '{self.task}' requires 'region'. "
                    "Set the AWS region (e.g. 'eu-central-1')."
                )
            if not self.profile:
                raise ValueError(
                    f"Bedrock routing rule for task '{self.task}' requires 'profile'. "
                    "Set the AWS profile name (e.g. 'default')."
                )
        return self


class RoutingConfig(BaseModel):
    """Task-based model routing configuration.

    Users define rules that map task types (context, reason, preflight,
    impact, lessons, learn, code, docs) to specific providers and models.
    The router never auto-assigns — all rules are explicit opt-in.

    Example YAML::

        routing:
          default_provider: groq
          default_model: llama-3.3-70b-versatile
          rules:
            - task: reason
              provider: anthropic
              model: claude-sonnet-4-6
              reason: "Reasoning needs strong multi-step logic"
            - task: context
              provider: groq
              model: llama-3.1-8b-instant
              reason: "Context lookups are simple — use fast model"
    """

    default_provider: str | None = None
    default_model: str | None = None
    rules: list[RoutingRuleConfig] = Field(default_factory=list)


class LoggingConfig(BaseModel):
    """Logging and tracing configuration."""

    level: str = "INFO"
    trace_messages: bool = True
    trace_dir: str = "./traces"


class NamedModelConfig(BaseModel):
    """Named model profile for node-to-model mapping."""

    backend: str
    model: str
    quantization: str = "none"
    api_key: str | None = None


class EuAiActConfig(BaseModel):
    """EU AI Act (Reg. (EU) 2024/1689) layer config — OFF by default (ADR-222 P5).

    Stored in graqle.yaml under ``governance.eu_ai_act``. This config is the
    DECLARED intent; the ENFORCED state is the tamper-evident latch recorded in
    ``.graqle/eu_ai_act_latch.jsonl`` (see graqle.compliance.eu_ai_act_latch).
    The gate (P5b) reads the latched state, not this yaml, so a hand-edit back to
    ``enabled: false`` cannot silently disable an enabled latch.

    Example YAML::

        governance:
          eu_ai_act:
            enabled: false              # off by default
            mode: blocking              # blocking | advisory
            risk_class: high            # high | limited | minimal

    HONEST FRAMING (ADR-222 D-3): the irreversible latch is a GraQle design that
    SUPPORTS the Act's record-keeping / traceability expectations. The Act does
    NOT itself require an un-disableable switch.
    """

    enabled: bool = False
    mode: Literal["blocking", "advisory"] = "blocking"
    risk_class: Literal["high", "limited", "minimal"] = "high"


class GovernancePolicyConfig(BaseModel):
    """Governance policy thresholds — stored in graqle.yaml under 'governance:'.

    All thresholds are tunable without code changes. Changes take effect on
    the next GovernanceMiddleware instantiation (i.e. next MCP server restart).

    CG-0x capability-gap controls are opt-in and default to disabled. Enable
    them incrementally to gate tool usage, enforce planning workflows, and
    control batch edit sizes. All CG-0x flags are safe to leave at their
    defaults (False/10) for existing deployments.

    Example YAML::

        governance:
          ts_hard_block: true
          review_threshold: 0.70
          block_threshold: 0.90
          auto_pass_max_radius: 2
          cumulative_radius_cap: 10
          audit_tool_calls: true
          workflow_enforce_gate: true
    """

    ts_hard_block: bool = True
    ts_patterns_file: str | None = None     # Path to ip_patterns.yml
    review_threshold: float = 0.70          # T2 gate threshold
    block_threshold: float = 0.90           # T3 block threshold
    auto_pass_max_radius: int = 2           # T1 max impact_radius for auto-pass
    auto_pass_max_risk: str = "LOW"         # T1 max risk level for auto-pass
    cumulative_radius_cap: int = 10         # Anti-gaming: max radius per actor per 24h
    cumulative_window_hours: int = 24       # Anti-gaming window
    audit_tool_calls: bool = True           # Write TOOL_EXECUTION KG nodes
    workflow_enforce_gate: bool = True      # Enforce governance gate in WorkflowOrchestrator
    workflow_require_preflight: bool = True # Require preflight in governed workflows
    workflow_require_learn: bool = True     # Require graq_learn at end of governed workflows

    # —— Capability-gap controls (CG-01 … CG-05) ——————————————————————————————
    session_gate_enabled: bool = True       # CG-01: HARD BLOCK tools until session start confirmed
    plan_mandatory: bool = True             # CG-02: HARD BLOCK write tools until graq_plan called
    edit_enforcement: bool = True           # CG-03: HARD BLOCK graq_write on code files → use graq_edit
    edit_batch_max: int = Field(default=10, ge=1)  # CG-04: max files per batch graq_edit call
    gcc_auto_commit: bool = False           # CG-05: auto-write GCC COMMIT after git commit

    # —— CG-MKT-01: EU AI Act Article 14 oversight gate ——————————————————————
    # Threshold below which automated write paths (graq edit / apply / auto)
    # REFUSE when --human-review-required is set or GRAQLE_EU_AI_ACT_MODE=on.
    # 0.75 is a PLACEHOLDER pending R25-EU-CALIB-01 (Research-Team-owned
    # calibration spike). The refusal envelope surfaces threshold_status to
    # signal whether the value is calibrated. See
    # graqle.compliance.article_14_gate.
    human_review_required_threshold: float = Field(default=0.75, ge=0.0, le=1.0)

    # —— ADR-222 P5: EU AI Act layer (OFF by default; enforced via tamper-evident
    # latch, not this yaml). P5a ships config + latch core; P5b wires the gate.
    eu_ai_act: EuAiActConfig = Field(default_factory=EuAiActConfig)

    @model_validator(mode="after")
    def _validate_edit_enforcement_requires_plan(self) -> GovernancePolicyConfig:
        """edit_enforcement=True requires plan_mandatory=True.

        CG-03 (edit_enforcement) gates native Edit calls and redirects them
        through graq_edit. Without CG-02 (plan_mandatory) active, there is no
        plan to validate edits against, making enforcement meaningless and
        potentially blocking all file modifications with no recovery path.
        """
        if self.edit_enforcement and not self.plan_mandatory:
            raise ValueError(
                "governance.edit_enforcement=True requires governance.plan_mandatory=True. "
                "CG-03 enforces that edits go through graq_edit, but without CG-02 "
                "(plan_mandatory) there is no plan to validate against. "
                "Set plan_mandatory: true alongside edit_enforcement: true."
            )
        return self


class DebateConfig(BaseModel):
    """Multi-model debate / ensemble configuration.

    Tuning parameters are loaded from ``.graqle/debate_config.json``
    at runtime.  Defaults here are safe non-revealing placeholders.
    """

    mode: str = "off"  # "off" | "debate" | "ensemble"
    panelists: list[str] = Field(default_factory=list)  # backend names from models dict
    judge_profile: str | None = None  # named model for synthesis judge
    max_rounds: int = 3
    convergence_threshold: float | None = None  # loaded from private config at runtime
    cost_ceiling_usd: float = Field(default=5.0)
    require_citation: bool = True
    ab_mode: bool = False  # A/B comparison mode
    decay_factor: float | None = None  # loaded from private config at runtime
    clearance_levels: dict[str, str] = Field(default_factory=dict)  # panelist -> clearance level

    @model_validator(mode="after")
    def _load_private_defaults(self) -> DebateConfig:
        """Fill None fields from private config at runtime."""
        from graqle.orchestration.debate_config import get as _cfg
        if self.convergence_threshold is None:
            self.convergence_threshold = float(_cfg("convergence_threshold"))
        if self.decay_factor is None:
            self.decay_factor = float(_cfg("decay_factor"))
        return self


class CalibrationConfig(BaseModel):
    """Confidence calibration configuration (R11, internal-pattern-B compliant)."""

    enabled: bool = False
    method: str = "temperature"  # temperature | platt | isotonic
    temperature: float = 1.0
    ece_target: float = 0.08
    mce_target: float = 0.15
    brier_target: float = 0.25
    bins: int = 10
    min_benchmark_samples: int = 50
    recalibrate_interval: int = 100
    benchmark_path: str | None = None
    persist_path: str = ".graqle/calibration/"


class CoordinatorConfig(BaseModel):
    """ReasoningCoordinator configuration (S6 MAG integration).

    Feature flag to enable ReasoningCoordinator in graph.areason().
    Disabled by default — opt-in via ``coordinator.enabled: true``.
    """

    enabled: bool = False
    max_specialists: int = 5
    specialist_timeout_seconds: float = 30.0
    decomposition_prompt: str = ""
    synthesis_prompt: str = ""


class RedactionConfig(BaseModel):
    """Privacy redaction configuration for document scanning."""

    enabled: bool = True
    patterns: list[str] = Field(default_factory=list)
    redact_api_keys: bool = True
    redact_passwords: bool = True
    redact_tokens: bool = True


class LLMRedactionConfig(BaseModel):
    """Content redaction for LLM-bound reasoning paths (C1 security gate).

    Controls whether sensitive node properties are scrubbed before being
    sent to external LLM backends during reasoning. Enabled by default.

    Example YAML::

        llm_redaction:
          enabled: true
          sensitive_keys: ["custom_secret", "internal_id"]
          redaction_marker: "[REDACTED]"
    """

    enabled: bool = True
    sensitive_keys: list[str] = Field(default_factory=list)
    redaction_marker: str = "[REDACTED]"


class LinkingConfig(BaseModel):
    """Auto-linking configuration for document-to-code connections."""

    exact: bool = True
    fuzzy: bool = True
    semantic: bool = False
    llm_assisted: bool = False
    semantic_threshold: float = 0.70
    fuzzy_threshold: float = 0.60
    llm_max_docs: int = 20
    max_edges_per_doc: int = 50


class DocScanConfig(BaseModel):
    """Document scanning configuration."""

    enabled: bool = True
    background: bool = True
    extensions: list[str] = Field(
        default_factory=lambda: [".pdf", ".docx", ".pptx", ".xlsx", ".md", ".txt"]
    )
    exclude_extensions: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    scan_dirs: list[str] = Field(default_factory=lambda: ["."])
    max_file_size_mb: float = 50.0
    chunk_max_chars: int = 1500
    chunk_overlap_chars: int = 100
    chunk_min_chars: int = 100
    linking: LinkingConfig = Field(default_factory=LinkingConfig)
    redaction: RedactionConfig = Field(default_factory=RedactionConfig)
    incremental: bool = True
    max_nodes: int = 0
    max_files: int = 0


class JSONScanConfig(BaseModel):
    """JSON file scanning configuration."""

    enabled: bool = True
    auto_detect: bool = True
    max_file_size_mb: float = 10.0
    exclude_patterns: list[str] = Field(
        default_factory=lambda: [
            "package-lock.json", "yarn.lock", "*.min.json",
            "node_modules/", ".git/", "__pycache__/", "dist/", ".next/",
        ]
    )
    categories: dict[str, bool] = Field(
        default_factory=lambda: {
            "DEPENDENCY_MANIFEST": True,
            "API_SPEC": True,
            "TOOL_CONFIG": True,
            "APP_CONFIG": True,
            "INFRA_CONFIG": True,
            "SCHEMA_FILE": True,
            "DATA_FILE": False,
        }
    )


class RuntimeSourceConfig(BaseModel):
    """A single runtime log source configuration."""

    type: str = "cloudwatch"  # "cloudwatch", "azure_monitor", "cloud_logging", "docker", "file"
    log_group: str = ""  # CloudWatch log group name
    log_path: str = ""  # Local file path
    region: str = ""  # Cloud region override
    scan_hours: float = 6  # How far back to look
    scan_interval: int = 300  # Scan interval in seconds
    service: str = ""  # Service name filter
    workspace_id: str = ""  # Azure Log Analytics workspace ID
    project_id: str = ""  # GCP project ID
    error_patterns: list[dict[str, str]] = Field(default_factory=list)


class RuntimeConfig(BaseModel):
    """Runtime observability configuration.

    Configures live log/metric fetching from cloud providers or local sources.
    Auto-detects the environment if provider is "auto".
    """

    enabled: bool = False  # Opt-in — must be explicitly enabled
    provider: str = "auto"  # "auto", "aws", "azure", "gcp", "local"
    sources: list[RuntimeSourceConfig] = Field(default_factory=list)
    auto_ingest: bool = False  # Auto-ingest runtime events into KG on graq grow
    max_events: int = 100  # Max events per fetch
    default_hours: float = 6  # Default lookback window


class ScanConfig(BaseModel):
    """Top-level scan configuration (code + docs + JSON)."""

    model_config = {"populate_by_name": True}

    exclude_patterns: list[str] = Field(default_factory=list)  # gitignore-style patterns for code scan
    docs: DocScanConfig = Field(default_factory=DocScanConfig)
    json_files: JSONScanConfig = Field(
        default_factory=JSONScanConfig,
        alias="json",
    )


class ChatConfig(BaseModel):
    """Chat surface configuration (T05, v0.51.6).

    Controls the graq_chat_* MCP tool family and the chat agent loop.
    Optional section in graqle.yaml; omitting it preserves all defaults
    (backward-compat with configs predating v0.51.6).
    """

    enabled: bool = False
    default_task_type: str = "chat_triage"
    max_turn_seconds: int = 300
    permission_mode: str = "ask"  # "ask", "auto_allow", "deny"


class AssuranceConfig(BaseModel):
    """CR-012 (DAG-2026): ``assurance:`` section of ``graqle.yaml``.

    ``enabled`` is DERIVED from the single-source environment flag
    ``GRAQLE_DAG_ENABLED`` (``graqle.assurance.settings.is_dag_enabled``) and is
    deliberately a read-only *property*, not a field (INV-FLAG-1):

    * it cannot be set from yaml — ``from_yaml`` rejects ``assurance.enabled``
      before env interpolation (``_reject_yaml_derived``) and ``extra="forbid"``
      rejects it at validation (INV-FLAG-2);
    * it is never serialised by ``model_dump()``, so a dumped config can be fed
      back through ``from_yaml`` without smuggling the flag into yaml
      (blueprint B1, Senior chain 1).

    The import of ``graqle.assurance`` is lazy so that, with the flag off, no
    pre-existing module loads the assurance package at import time.
    """

    model_config = ConfigDict(extra="forbid")

    @property
    def enabled(self) -> bool:
        from graqle.assurance.settings import is_dag_enabled

        return is_dag_enabled()


class GraqleConfig(BaseModel):
    """Root configuration for a GraQle instance."""

    model: ModelConfig = Field(default_factory=ModelConfig)
    graph: GraphConfig = Field(default_factory=GraphConfig)
    activation: ActivationConfig = Field(default_factory=ActivationConfig)
    skills: SkillConfig = Field(default_factory=SkillConfig)
    orchestration: OrchestrationConfig = Field(default_factory=OrchestrationConfig)
    observer: ObserverConfig = Field(default_factory=ObserverConfig)
    cost: CostConfig = Field(default_factory=CostConfig)
    reformulator: ReformulatorConfig = Field(default_factory=ReformulatorConfig)
    routing: RoutingConfig = Field(default_factory=RoutingConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    embeddings: EmbeddingsConfig = Field(default_factory=EmbeddingsConfig)
    scan: ScanConfig = Field(default_factory=ScanConfig)
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
    domain: str = "custom"
    project_name: str = ""       # Human-readable project identity (settable in graqle.yaml)
    source_mode: str = "auto"    # "local", "cloud", "hybrid", "auto" (auto = detect at runtime)
    models: dict[str, NamedModelConfig] = Field(default_factory=dict)
    node_models: dict[str, str] = Field(default_factory=dict)
    governance: GovernancePolicyConfig = Field(default_factory=GovernancePolicyConfig)
    debate: DebateConfig = Field(default_factory=DebateConfig)
    calibration: CalibrationConfig = Field(default_factory=CalibrationConfig)
    llm_redaction: LLMRedactionConfig = Field(default_factory=LLMRedactionConfig)
    coordinator: CoordinatorConfig = Field(default_factory=CoordinatorConfig)
    backends: BackendsConfig = Field(default_factory=BackendsConfig)
    chat: ChatConfig = Field(default_factory=ChatConfig)
    attestation: AttestationConfig = Field(default_factory=AttestationConfig)
    # CR-012 (DAG-2026): `assurance.enabled` is derived from GRAQLE_DAG_ENABLED and
    # is rejected if present in graqle.yaml (see _reject_yaml_derived).
    assurance: AssuranceConfig = Field(default_factory=AssuranceConfig)

    # G4 (Wave 2 Phase 4): additional protected file patterns requiring
    # reviewer approval on write. Extends CG-14 defaults (graqle.yaml,
    # pyproject.toml, .mcp.json, .claude/settings.json) additively.
    # Patterns use fnmatch glob syntax (*, ?, [seq], **).
    # Example: ["deploy/**/*.yml", "terraform/**", ".env.production"]
    protected_paths: list[str] = Field(
        default_factory=list,
        description=(
            "G4: Additional file path patterns requiring reviewer approval on "
            "write. Extends CG-14 defaults. fnmatch glob syntax."
        ),
    )

    # CG-12 (Wave 2 Phase 6): web fetch/search hostname allowlist.
    # Empty list preserves legacy allow-all behavior for back-compat;
    # SSRF-adjacent checks (IP literal blocking, redirect blocking,
    # scheme enforcement) ALWAYS run regardless of this setting.
    # Patterns use fnmatch glob syntax on hostname only (no port/path).
    # Example: ["github.com", "*.github.com", "docs.python.org"]
    web_allowlist: list[str] = Field(
        default_factory=list,
        description=(
            "CG-12: Hostname allowlist for graq_web_search/graq_web_fetch. "
            "Empty = legacy allow-all (SSRF checks still run)."
        ),
    )

    @model_validator(mode="after")
    def _warn_deprecated_connector(self) -> GraqleConfig:
        """Emit deprecation warning if graph.connector is neo4j/neptune."""
        import warnings
        if self.graph.connector.lower() in ("neo4j", "neptune"):
            warnings.warn(
                f"graph.connector='{self.graph.connector}' is deprecated. "
                f"Migrate to the new 'backends:' section in graqle.yaml. "
                f"Example:\n"
                f"  backends:\n"
                f"    neo4j:\n"
                f"      enabled: true\n"
                f"      uri: bolt://localhost:7687\n"
                f"This config will stop working in a future release.",
                DeprecationWarning,
                stacklevel=2,
            )
        return self

    @model_validator(mode="after")
    def _validate_debate_panelists(self) -> GraqleConfig:
        """Ensure debate panelists reference defined model profiles."""
        if self.debate.mode == "off":
            return self
        models_dict = self.models or {}
        missing = [p for p in self.debate.panelists if p not in models_dict]
        if missing:
            raise ValueError(
                f"debate.panelists references undefined model profiles: {missing}. "
                f"Available: {sorted(models_dict.keys())}"
            )
        if len(self.debate.panelists) < 2:
            raise ValueError(
                f"debate.mode={self.debate.mode!r} requires at least 2 panelists, "
                f"got {len(self.debate.panelists)}."
            )
        if len(self.debate.panelists) > 7:
            logger.warning(
                "debate.panelists has %d entries (>7); "
                "large panels increase cost and latency with diminishing returns.",
                len(self.debate.panelists),
            )
        return self

    # CR-002 PR-002c: process-scoped set tracking which callers have already
    # been warned. Prevents log spam — each caller gets ONE warning per
    # process, even when from_yaml is invoked many times during a session.
    _resolver_deprecation_warned: ClassVar[set[str]] = set()

    @classmethod
    def from_yaml(cls, path: str | Path) -> GraqleConfig:
        """Load configuration from a YAML file.

        CR-002 PR-002c: When ``GRAQLE_USE_RESOLVER`` is set (the user has
        opted into the new resolver path), this method emits a
        ``PendingDeprecationWarning`` the FIRST time each caller invokes it
        with a still-unmigrated direct-yaml-path. The warning is silent for
        users NOT using the resolver — direct ``from_yaml`` continues to be
        the supported public API until PR-002d removes the shim.

        The warning is fired with ``stacklevel=2`` so the user sees their
        own call site, not this method. Subsequent calls from the same
        caller frame are suppressed via ``_resolver_deprecation_warned``.

        Migration: replace ``GraqleConfig.from_yaml("graqle.yaml")`` with
        ``resolve_config().yaml_source`` (then call ``from_yaml`` on the
        returned path) or use the resolver's higher-level helpers.

        Raises:
            graqle.assurance.settings.ConfigurationError: CR-012 (DAG-2026).
                (a) ``assurance.enabled`` is present in the yaml — it is derived
                from ``GRAQLE_DAG_ENABLED`` and has no yaml form; or (b) the
                flag is ON and a required ``GRAQLE_DAG_*`` setting is absent
                or invalid. This is the intended fail-closed startup boundary
                (INV-FLAG-4): every yaml load is a startup boundary. With the
                flag OFF (the default) neither condition can fire.
        """
        # CR-002 PR-002c: emit deprecation warning when resolver is enabled
        # but the caller still routes through direct from_yaml. Suppress for
        # the resolver's own from_yaml call (resolver returns yaml_source as
        # the explicit path) — detect via the path string matching the
        # resolved one. Cheaper heuristic: only warn when the path is the
        # legacy "graqle.yaml" relative form. The resolver always passes an
        # absolute path it discovered, so resolver-driven calls are skipped.
        try:
            import warnings as _warnings

            # CR-002 PR-002c-2b: delegate flag parsing to is_resolver_enabled
            # so the post-flip semantics (env-unset -> ON, only 0/false/no
            # opt out) stay in lock-step with the resolver entry point.
            # Falling back to False on ImportError keeps from_yaml usable in
            # minimal install footprints where resolver is unavailable.
            try:
                from graqle.config.resolver import is_resolver_enabled as _is_resolver_enabled
                _flag_on = _is_resolver_enabled()
            except ImportError:
                _flag_on = False
            _path_obj = Path(path) if not isinstance(path, Path) else path
            _is_relative_legacy_path = (
                not _path_obj.is_absolute()
                and _path_obj.name == "graqle.yaml"
            )
            if _flag_on and _is_relative_legacy_path:
                import sys as _sys
                # Caller-site fingerprint = filename + line. One warning per
                # caller per process, no matter how many invocations.
                _frame = _sys._getframe(1)
                _site = f"{_frame.f_code.co_filename}:{_frame.f_lineno}"
                if _site not in cls._resolver_deprecation_warned:
                    cls._resolver_deprecation_warned.add(_site)
                    _warnings.warn(
                        "GraqleConfig.from_yaml('graqle.yaml') is being phased "
                        "out in favour of graqle.config.resolver.resolve_config(). "
                        "Migrate to "
                        "  from graqle.config.resolver import resolve_config\n"
                        "  cfg = GraqleConfig.from_yaml(str(resolve_config().yaml_source))\n"
                        "or call resolve_config() / resolve_neo4j() directly. "
                        "Warning emitted once per call site because "
                        "GRAQLE_USE_RESOLVER is enabled. Silent when the flag is off.",
                        PendingDeprecationWarning,
                        stacklevel=2,
                    )
        except Exception:  # noqa: BLE001 — never let the warning path break loading
            pass

        path = Path(path)
        if not path.exists():
            # Check for deprecated cognigraph.yaml
            if path.name == "graqle.yaml":
                legacy = path.parent / "cognigraph.yaml"
                if legacy.exists():
                    import warnings
                    warnings.warn(
                        "cognigraph.yaml is deprecated and will stop working in v0.26. "
                        "Rename to graqle.yaml: mv cognigraph.yaml graqle.yaml",
                        DeprecationWarning,
                        stacklevel=2,
                    )
                    path = legacy
                else:
                    raise FileNotFoundError(f"Config file not found: {path}")
            else:
                raise FileNotFoundError(f"Config file not found: {path}")

        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f)

        if raw is None:
            raw = {}

        # Migrate v0.23.x schema: backend.provider/model -> model.backend/model
        raw = _migrate_old_schema(raw)

        # SECURITY: reject secret-class fields present in graqle.yaml BEFORE env
        # interpolation, so a ${ENV_REF} value cannot obscure the fact that the
        # field was supplied via yaml at all. Secret-class fields are env-var-only
        # (read from their dedicated GRAQLE_* binding at config-build time), never
        # from yaml — whether as a literal or an env-reference. This is
        # defense-in-depth ahead of the per-field validators in attestation_config.
        _reject_yaml_secrets(raw)
        # CR-012 (DAG-2026, INV-FLAG-2): `assurance.enabled` is DERIVED from the
        # GRAQLE_DAG_ENABLED environment flag. Its mere presence in yaml — even
        # as a ${ENV_REF}, even when equal to the env value — is an error, so
        # this also runs BEFORE env interpolation.
        _reject_yaml_derived(raw)

        # Interpolate environment variables
        raw = _interpolate_env(raw)
        # Pass source="yaml" so secret-class field validators (e.g.
        # AttestationConfig.security.webhook_alert_url) can reject secrets that
        # must be supplied via environment variables, not graqle.yaml.
        cfg = cls.model_validate(raw, context={"source": "yaml"})
        # CR-012 (DAG-2026, blueprint B1 / INV-FLAG-4): startup validator. With
        # the flag off this is a single environment read; with the flag on it
        # fails closed (ConfigurationError) if any required DAG setting is absent.
        _validate_dag_flag(cfg)
        return cfg

    @classmethod
    def default(cls) -> GraqleConfig:
        """Return default configuration."""
        return cls()


def _migrate_old_schema(raw: dict[str, Any]) -> dict[str, Any]:
    """Detect and migrate v0.23.x config schema to v0.24.0+ format.

    v0.23.x used:
        backend:
          provider: bedrock
          model: claude-sonnet-4-6
          region: eu-west-1

    v0.24.0+ uses:
        model:
          backend: bedrock
          model: claude-sonnet-4-6
          region: eu-west-1
    """
    if not isinstance(raw, dict):
        return raw

    old_backend = raw.get("backend")
    if not isinstance(old_backend, dict):
        return raw

    # Only migrate if "backend" has provider/model keys (old schema)
    # and "model" section doesn't already exist or is incomplete
    has_old_keys = "provider" in old_backend or "model" in old_backend
    if not has_old_keys:
        return raw

    model_section = raw.get("model", {})
    if not isinstance(model_section, dict):
        model_section = {}

    # Only migrate if model.backend isn't already explicitly set to a real value
    if model_section.get("backend") not in (None, "local"):
        return raw

    # Perform migration
    migrated: dict[str, Any] = {}
    if "provider" in old_backend:
        migrated["backend"] = old_backend["provider"]
    if "model" in old_backend:
        migrated["model"] = old_backend["model"]
    if "region" in old_backend:
        migrated["region"] = old_backend["region"]
    if "api_key" in old_backend:
        migrated["api_key"] = old_backend["api_key"]
    if "host" in old_backend:
        migrated["host"] = old_backend["host"]
    if "endpoint" in old_backend:
        migrated["endpoint"] = old_backend["endpoint"]

    # Merge: explicit model section wins over migrated values
    merged = {**migrated, **model_section}
    raw["model"] = merged

    # Remove old backend section so pydantic doesn't choke on it
    del raw["backend"]

    logger.warning(
        "DEPRECATED: Config uses v0.23.x schema (backend.provider: %s). "
        "Auto-migrated to v0.24.0 format (model.backend: %s). "
        "Update your config file — the old format will stop working in v0.26.",
        old_backend.get("provider", "?"),
        merged.get("backend", "?"),
    )

    return raw


# Secret-class fields that must NEVER appear in graqle.yaml (literal OR ${env-ref}).
# Each entry is a dotted path into the raw config dict. These values are read at
# config-build time from their dedicated environment variable bindings only.
_YAML_FORBIDDEN_SECRET_PATHS: tuple[tuple[str, ...], ...] = (
    ("attestation", "security", "webhook_alert_url"),
)


def _reject_yaml_secrets(raw: Any) -> None:
    """Raise ValueError if any secret-class field is present in the raw yaml dict.

    Runs BEFORE ``_interpolate_env`` so that an ``${ENV_REF}`` value cannot hide
    that the field was supplied via yaml. Secret-class fields are env-var-only.
    """
    if not isinstance(raw, dict):
        return
    for path in _YAML_FORBIDDEN_SECRET_PATHS:
        node: Any = raw
        for key in path[:-1]:
            if not isinstance(node, dict) or key not in node:
                node = None
                break
            node = node[key]
        if isinstance(node, dict) and path[-1] in node and node[path[-1]] is not None:
            dotted = ".".join(path)
            env_var = "GRAQLE_" + "_".join(path).upper()
            raise ValueError(
                f"{dotted} is a secret-class field and must not be set in "
                f"graqle.yaml (neither as a literal nor as a ${{ENV_REF}}). "
                f"Provide it via the {env_var} environment variable instead."
            )


# CR-012 (DAG-2026): config keys that are DERIVED from the environment and must
# never appear in graqle.yaml, not even with a value equal to the environment's.
# Dotted paths into the raw yaml dict, like _YAML_FORBIDDEN_SECRET_PATHS above.
_YAML_FORBIDDEN_DERIVED_PATHS: tuple[tuple[str, ...], ...] = (
    ("assurance", "enabled"),
)


def _reject_yaml_derived(raw: Any) -> None:
    """Raise ``ConfigurationError`` if a derived key is present in the raw yaml.

    Runs BEFORE ``_interpolate_env`` (a ``${GRAQLE_DAG_ENABLED}`` reference is
    still a yaml-sourced flag). Unlike ``_reject_yaml_secrets``, presence with a
    ``null`` value is also rejected: the key has no legitimate yaml form.
    """
    if not isinstance(raw, dict):
        return
    for path in _YAML_FORBIDDEN_DERIVED_PATHS:
        node: Any = raw
        for key in path[:-1]:
            if not isinstance(node, dict) or key not in node:
                node = None
                break
            node = node[key]
        if isinstance(node, dict) and path[-1] in node:
            from graqle.assurance.settings import ENV_FLAG, ConfigurationError

            dotted = ".".join(path)
            raise ConfigurationError(
                f"{dotted} is derived from the {ENV_FLAG} environment variable and "
                "must not be set in graqle.yaml (its presence is the violation, even "
                "when equal to the environment value or given as a ${ENV_REF}). "
                f"Remove the key and set {ENV_FLAG} in the environment."
            )


def _validate_dag_flag(cfg: GraqleConfig) -> None:
    """CR-012 startup validator (blueprint B1). Lazy import keeps the assurance
    package out of the flag-off import graph of every other module."""
    from graqle.assurance.settings import validate_flag_consistency

    validate_flag_consistency(cfg)


def _interpolate_env(obj: Any) -> Any:
    """Recursively interpolate ${ENV_VAR} patterns in config values."""
    if isinstance(obj, str):
        if obj.startswith("${") and obj.endswith("}"):
            var_name = obj[2:-1]
            return os.environ.get(var_name, obj)
        return obj
    elif isinstance(obj, dict):
        return {k: _interpolate_env(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_interpolate_env(item) for item in obj]
    return obj
