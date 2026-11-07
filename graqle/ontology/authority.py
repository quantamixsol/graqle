"""Authority level of a source and the authoritative-claim rule (CR-021 sections 5.1-5.3).

"Authority" here means the *authority level of a source*: how official the
Instruction or Policy that governs a claim is (legal text above a pipeline
inference). It is unrelated to a person's entitlement through a role.

* :class:`AuthorityLevel` carries six names and no numeric weights. The order is
  the position in :data:`DEFAULT_AUTHORITY_ORDER` (highest first); ``precedence``
  is derived from that position, never typed by hand. A deployment may extend
  the set through private configuration by building its own
  :class:`AuthorityOrder`.
* An ``authority`` value outside the configured order is an error
  (:class:`AuthorityError`), never coerced to ``DRAFT``.
* :func:`choose_governing` picks exactly one version of a
  ``(canonical_id, scope_key)`` key by a total order, so the result does not
  depend on row order: highest authority level of the governing Instruction or
  Policy, then latest ``valid_from``, then latest ``asserted_at``, then smallest
  ``id``.
* :func:`equal_authority_conflicts` finds ``CONTRADICTS`` edges between two
  nodes of equal authority level that have no resolution event. Such a pair is
  never resolved by the precedence rule; both stay blocked until a resolution
  exists.

The module reads plain mappings and does no I/O.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from enum import Enum
from typing import Any

__all__ = [
    "DEFAULT_AUTHORITY_ORDER",
    "AuthorityError",
    "AuthorityLevel",
    "AuthorityOrder",
    "authority_by_node",
    "choose_governing",
    "equal_authority_conflicts",
    "governing_by_key",
]

_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


class AuthorityError(ValueError):
    """An authority value is outside the configured set, or an input is malformed."""


class AuthorityLevel(str, Enum):
    """Default authority levels of a source, named only (order lives in the order tuple)."""

    REGULATORY_SOURCE = "REGULATORY_SOURCE"
    VERIFIED_INSTRUMENT = "VERIFIED_INSTRUMENT"
    GOVERNANCE_RATIFIED = "GOVERNANCE_RATIFIED"
    HUMAN_ASSERTED = "HUMAN_ASSERTED"
    SYSTEM_INFERRED = "SYSTEM_INFERRED"
    DRAFT = "DRAFT"


#: Highest first. The position is the only thing that ranks a level.
DEFAULT_AUTHORITY_ORDER: tuple[str, ...] = tuple(level.value for level in AuthorityLevel)


class AuthorityOrder:
    """An ordered, closed set of authority level names, highest first."""

    def __init__(self, levels: Sequence[str] = DEFAULT_AUTHORITY_ORDER) -> None:
        names = tuple(levels)
        if not names:
            raise AuthorityError("an authority order needs at least one level")
        for n in names:
            if not isinstance(n, str) or not _NAME_RE.match(n):
                raise AuthorityError(f"invalid authority level name {n!r}")
        if len(set(names)) != len(names):
            raise AuthorityError("authority level names must be distinct")
        self._levels = names

    @property
    def levels(self) -> tuple[str, ...]:
        return self._levels

    def validate(self, value: Any) -> str:
        """Return the level name; an unknown value raises, it is never coerced."""
        name = value.value if isinstance(value, Enum) else value
        if not isinstance(name, str) or name not in self._levels:
            raise AuthorityError(f"authority {value!r} is not in the configured set")
        return name

    def precedence(self, value: Any) -> int:
        """Derived from position: the highest level gets the largest number."""
        return len(self._levels) - self._levels.index(self.validate(value))

    def rank(self, value: Any | None) -> int:
        """``precedence``, or 0 for no governing instruction (ranks below every level)."""
        return 0 if value is None else self.precedence(value)


_DEFAULT_ORDER = AuthorityOrder()

_GOVERNING_KINDS = ("GOVERNED_BY",)


def authority_by_node(
    nodes: Mapping[str, Mapping[str, Any]],
    edges: Iterable[Mapping[str, Any]],
    order: AuthorityOrder = _DEFAULT_ORDER,
) -> dict[str, str]:
    """Highest authority level of the Instruction/Policy each node is GOVERNED_BY.

    ``edges`` carry ``source_id``, ``target_id`` and ``kind``. A node with no
    governing instruction that carries an ``authority`` value is absent from the
    result (it ranks below every governed node). An unknown ``authority`` value
    on a governing node raises :class:`AuthorityError`.
    """
    best: dict[str, str] = {}
    for e in edges:
        if e.get("kind") not in _GOVERNING_KINDS:
            continue
        gov = nodes.get(str(e.get("target_id")))
        if gov is None or gov.get("authority") is None:
            continue
        level = order.validate(gov["authority"])
        src = str(e["source_id"])
        if src not in best or order.precedence(level) > order.precedence(best[src]):
            best[src] = level
    return best


def choose_governing(
    candidates: Iterable[Mapping[str, Any]],
    authority_of: Mapping[str, str],
    order: AuthorityOrder = _DEFAULT_ORDER,
) -> Mapping[str, Any] | None:
    """The one candidate that governs, by the section 5.2 total order; ``None`` if empty.

    Invariant under any permutation of ``candidates``: the key is
    ``(authority rank, valid_from, asserted_at)`` maximised, then the smallest
    ``id`` among exact ties.
    """
    rows = list(candidates)
    if not rows:
        return None
    for r in rows:
        for f in ("id", "valid_from", "asserted_at"):
            if not isinstance(r.get(f), str) or not r[f]:
                raise AuthorityError(f"candidate is missing {f}")

    def key(r: Mapping[str, Any]) -> tuple[int, str, str]:
        return (order.rank(authority_of.get(str(r["id"]))), r["valid_from"], r["asserted_at"])

    top = max(key(r) for r in rows)
    return min((r for r in rows if key(r) == top), key=lambda r: r["id"])


def governing_by_key(
    nodes: Iterable[Mapping[str, Any]],
    authority_of: Mapping[str, str],
    order: AuthorityOrder = _DEFAULT_ORDER,
) -> dict[tuple[str, str], Mapping[str, Any]]:
    """Apply :func:`choose_governing` per ``(canonical_id, scope_key)``.

    A node without a ``canonical_id`` is its own key (it has no other versions).
    """
    groups: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for n in nodes:
        cid = str(n.get("canonical_id") or n.get("id"))
        groups.setdefault((cid, str(n.get("scope_key"))), []).append(n)
    out: dict[tuple[str, str], Mapping[str, Any]] = {}
    for k in sorted(groups):
        chosen = choose_governing(groups[k], authority_of, order)
        assert chosen is not None  # groups are never empty
        out[k] = chosen
    return out


def equal_authority_conflicts(
    current_nodes: Mapping[str, Mapping[str, Any]],
    edges: Iterable[Mapping[str, Any]],
    authority_of: Mapping[str, str],
    order: AuthorityOrder = _DEFAULT_ORDER,
) -> list[tuple[str, str]]:
    """Unresolved CONTRADICTS pairs of two current nodes at equal authority level.

    Both nodes of each returned pair must stay blocked from activation until a
    resolution edge carrying a ``resolution_event_id`` exists. A pair whose
    levels differ is not returned: the precedence rule resolves across levels
    only. Two nodes that both have no governing instruction are equal.
    """
    blocked: set[tuple[str, str]] = set()
    for e in edges:
        if e.get("kind") != "CONTRADICTS" or e.get("resolution_event_id"):
            continue
        a, b = str(e["source_id"]), str(e["target_id"])
        if a not in current_nodes or b not in current_nodes:
            continue
        if order.rank(authority_of.get(a)) == order.rank(authority_of.get(b)):
            blocked.add((min(a, b), max(a, b)))
    return sorted(blocked)
