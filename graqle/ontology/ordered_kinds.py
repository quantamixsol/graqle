"""Single registry of ordered edge kinds (CR-021 section 6.9).

An *ordered kind* is a ``RELATES_TO`` edge kind that carries the shared ordering
rule (d) and DB cardinality properties. Before this module the set was written
out in four places that had to agree (verifier, write path, ops, constraint
list). Now each kind is declared once, here, and every consumer derives from
:data:`ORDERED_KIND_REGISTRY`:

* the verifier (``assurance_integrity``): kinds, cardinality properties, the
  relationship constraints and their shapes;
* the ops module (``assurance_ops``): the ordered-kind set and the reserved
  property names;
* the private write path (``_assurance_write``): the per-kind CREATE Cypher.

Adding a kind is one :meth:`OrderedKindRegistry.register` call in
:func:`_build_default_registry`. A kind declares its cardinality properties and
its ordering predicate. The predicate either embeds in the shared order
``f(n) = (asserted_at, valid_from)`` (``embeds_in_shared_order=True``, the only
mode the shared acyclicity argument covers) or carries its own written proof in
``own_proof``; a kind with neither is refused. A test diffs this registry against
each consumer so a kind present in some places and not others fails CI.

The module is dependency-free (standard library only) so every consumer can
import it without a cycle. Property and constraint names are validated against
a strict identifier pattern because the write path splices them into static
Cypher (property names cannot be query parameters).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "ORDERED_KIND_REGISTRY",
    "OrderedKind",
    "OrderedKindError",
    "OrderedKindRegistry",
]

_KIND_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_PROP_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class OrderedKindError(ValueError):
    """A kind declaration or a registry mutation was refused."""


@dataclass(frozen=True)
class OrderedKind:
    """One ordered edge kind and everything its consumers derive from it."""

    name: str
    in_prop: str
    out_prop: str
    #: the kind's ordering predicate embeds in the shared ``f`` order
    embeds_in_shared_order: bool = True
    #: a kind that does not embed must carry its own acyclicity proof
    own_proof: str = ""
    #: extra clause: ``source.valid_from > target.valid_from`` (SUPERSEDES)
    requires_valid_from_increase: bool = False

    def __post_init__(self) -> None:
        if not _KIND_RE.match(self.name):
            raise OrderedKindError(f"invalid ordered kind name {self.name!r}")
        for p in (self.in_prop, self.out_prop):
            if not _PROP_RE.match(p):
                raise OrderedKindError(f"invalid cardinality property {p!r}")
        if self.in_prop == self.out_prop:
            raise OrderedKindError("in_prop and out_prop must differ")
        if not self.embeds_in_shared_order and not self.own_proof.strip():
            raise OrderedKindError(
                f"{self.name}: an ordering that does not embed in the shared f order "
                "must carry its own proof"
            )

    @property
    def cardinality_props(self) -> tuple[str, str]:
        return (self.in_prop, self.out_prop)

    def constraint_name(self, prop: str) -> str:
        return f"relates_to_{prop}"

    def constraints(self) -> dict[str, str]:
        """Constraint name -> Cypher, one uniqueness constraint per property."""
        return {
            self.constraint_name(p): (
                f"CREATE CONSTRAINT {self.constraint_name(p)} IF NOT EXISTS "
                f"FOR ()-[r:RELATES_TO]-() REQUIRE r.{p} IS UNIQUE"
            )
            for p in self.cardinality_props
        }

    def constraint_shapes(self) -> dict[str, tuple[str, str, tuple[str, ...]]]:
        """Constraint name -> (type, rel type, properties) the DB must enforce."""
        return {
            self.constraint_name(p): ("RELATIONSHIP_PROPERTY_UNIQUENESS", "RELATES_TO", (p,))
            for p in self.cardinality_props
        }

    def create_edge_set_clause(self) -> str:
        """Static Cypher ``SET`` tail that derives both properties from the endpoints."""
        return f", r.{self.in_prop} = b.id, r.{self.out_prop} = a.id"


class OrderedKindRegistry:
    """Declares ordered kinds; refuses duplicates and colliding properties."""

    def __init__(self) -> None:
        self._kinds: dict[str, OrderedKind] = {}
        self._sealed = False

    def register(self, kind: OrderedKind) -> OrderedKind:
        if self._sealed:
            raise OrderedKindError("registry is sealed")
        if kind.name in self._kinds:
            raise OrderedKindError(f"ordered kind {kind.name} already registered")
        taken = {p for k in self._kinds.values() for p in k.cardinality_props}
        clash = taken.intersection(kind.cardinality_props)
        if clash:
            raise OrderedKindError(f"cardinality properties already in use: {sorted(clash)}")
        self._kinds[kind.name] = kind
        return kind

    def seal(self) -> OrderedKindRegistry:
        self._sealed = True
        return self

    def __iter__(self) -> Iterator[OrderedKind]:
        return iter(self._kinds.values())

    def __contains__(self, name: object) -> bool:
        return name in self._kinds

    def __len__(self) -> int:
        return len(self._kinds)

    def get(self, name: str) -> OrderedKind | None:
        return self._kinds.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(self._kinds)

    def cardinality(self) -> dict[str, tuple[str, str]]:
        return {k.name: k.cardinality_props for k in self}

    def all_cardinality_props(self) -> tuple[str, ...]:
        return tuple(p for k in self for p in k.cardinality_props)

    def constraints(self) -> dict[str, str]:
        return {n: c for k in self for n, c in k.constraints().items()}

    def constraint_shapes(self) -> dict[str, tuple[str, str, tuple[str, ...]]]:
        return {n: s for k in self for n, s in k.constraint_shapes().items()}

    def ordering_violation(
        self, kind: str, source: Mapping[str, Any], target: Mapping[str, Any]
    ) -> str | None:
        """Rule (d). ``None`` when well ordered, else the reason.

        Timestamps must be canonical ``YYYY-MM-DDTHH:MM:SSZ`` (one width, so
        string order is time order); anything else is a violation, never compared.
        An unregistered kind is a violation, not a pass.
        """
        spec = self._kinds.get(kind)
        if spec is None:
            return f"{kind} is not a registered ordered kind"
        vals: dict[tuple[str, str], str] = {}
        for side, node in (("source", source), ("target", target)):
            for f in ("asserted_at", "valid_from"):
                v = node.get(f)
                if not isinstance(v, str) or not _ISO_UTC.match(v):
                    return f"{side}.{f} missing or not canonical"
                vals[(side, f)] = v
        f_src = (vals[("source", "asserted_at")], vals[("source", "valid_from")])
        f_tgt = (vals[("target", "asserted_at")], vals[("target", "valid_from")])
        if not f_src > f_tgt:
            return "(asserted_at, valid_from) does not strictly decrease from source to target"
        if spec.requires_valid_from_increase and not (
            vals[("source", "valid_from")] > vals[("target", "valid_from")]
        ):
            return f"{kind} needs source.valid_from > target.valid_from"
        return None


def _build_default_registry() -> OrderedKindRegistry:
    reg = OrderedKindRegistry()
    reg.register(
        OrderedKind(
            "SUPERSEDES",
            "supersedes_in",
            "supersedes_out",
            requires_valid_from_increase=True,
        )
    )
    reg.register(OrderedKind("CORRECTS", "corrects_in", "corrects_out"))
    return reg.seal()


#: The one source for every ORDERED_KINDS consumer (AC-12).
ORDERED_KIND_REGISTRY: OrderedKindRegistry = _build_default_registry()
