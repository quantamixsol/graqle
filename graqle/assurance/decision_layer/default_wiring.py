"""DAG-WIRE-01: default wiring of the decision layer into the packaged runtime provider.

Providers come only from explicit configuration (:func:`configure_layer_provider`); there is no
entry-point or environment discovery. Three states:

* nothing configured  -> pass-through: the layer is built and called and answers NOT_APPLICABLE
  (no opinion), so the final verdict equals the one without the layer. No model call, no network
  call, no file written.
* partly configured   -> ``ConfigurationError`` naming the missing part, at build time.
* fully configured    -> active: the configured stage decides (still never lowers strictness).

No ontology, rulebook, prompt, vocabulary or threshold is held here.

Public explicit-configuration API (M-1): :func:`configure_layer_provider` has no caller inside this
package on purpose. An embedding application (or the private provider package) calls it once at
start-up, before the first provider build; the SDK never discovers a provider by itself.

``ontology`` and ``extractor`` are opaque to the SDK (M-2): they are only checked for presence, and
are not validated or called here. The configured ``stage`` owns them and is the only part invoked.
"""

from __future__ import annotations

# -- graqle:intelligence --
# module: graqle.assurance.decision_layer.default_wiring
# risk: MEDIUM (start-up wiring of the default-ON layer)
# dependencies: graqle.assurance.decision_layer.bridge, graqle.config.exceptions
# constraints: private repo only; no provider auto-discovery; no defaults for rules or thresholds
# -- /graqle:intelligence --
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from graqle.assurance.decision_layer.bridge import NOT_APPLICABLE
from graqle.config.exceptions import ConfigurationError

logger = logging.getLogger(__name__)

__all__ = [
    "LayerConfigurationError",
    "LayerProvider",
    "LayerWiring",
    "clear_layer_provider",
    "configure_layer_provider",
    "resolve_layer_wiring",
]

LayerStage = Callable[[Any, Any], Any]


class LayerConfigurationError(ConfigurationError):
    """A partly configured layer provider; surfaced as-is at build time (CR-R26-SDK B1)."""


@dataclass(frozen=True)
class LayerProvider:
    """The explicitly configured parts of a layer provider; all three are needed to be active."""

    ontology: Any = None
    extractor: Any = None
    stage: LayerStage | None = None


@dataclass(frozen=True)
class LayerWiring:
    stage: LayerStage
    mode: str  # "pass-through" | "active"
    provider_configured: bool


class _NoOpinion:
    outcome = NOT_APPLICABLE


def _not_applicable_stage(candidate: Any, ctx: Any) -> Any:
    return _NoOpinion()


_PROVIDER: LayerProvider | None = None
_PROVIDER_LOCK = threading.Lock()


def configure_layer_provider(provider: LayerProvider) -> None:
    """Register the explicit provider used by the next provider build."""
    global _PROVIDER
    with _PROVIDER_LOCK:
        _PROVIDER = provider


def clear_layer_provider() -> None:
    """Reset to the unconfigured (pass-through) state."""
    global _PROVIDER
    with _PROVIDER_LOCK:
        _PROVIDER = None


def resolve_layer_wiring() -> LayerWiring:
    """Resolve the configured provider into a stage. Raises ConfigurationError if partial."""
    with _PROVIDER_LOCK:
        p = _PROVIDER
    parts = (
        ("ontology", getattr(p, "ontology", None)),
        ("extractor", getattr(p, "extractor", None)),
        ("stage", getattr(p, "stage", None)),
    )
    missing = [name for name, value in parts if value is None]
    if len(missing) == len(parts):
        wiring = LayerWiring(_not_applicable_stage, "pass-through", False)
    elif missing:
        raise LayerConfigurationError(
            "decision_layer: provider is partly configured; missing: " + ", ".join(missing)
        )
    else:
        stage = getattr(p, "stage", None)
        if stage is None:  # unreachable while `missing` is empty; fail closed, never assert
            raise LayerConfigurationError("decision_layer: provider stage is not available")
        wiring = LayerWiring(stage, "active", True)
    logger.info(
        "decision layer on; provider %s; mode %s",
        "configured" if wiring.provider_configured else "not configured",
        wiring.mode,
    )
    return wiring
