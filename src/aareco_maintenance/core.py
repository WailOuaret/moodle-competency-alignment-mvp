"""Versioned, content-addressed primitives for the AARECO P456 engine.

This module intentionally implements familiar incremental-computation and
Web-Annotation ideas; it makes their inputs explicit for auditability.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, asdict
from hashlib import sha256
import json
from graphlib import TopologicalSorter, CycleError
from typing import Any, Callable, Mapping, Sequence


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value: Any) -> str:
    return sha256(canonical(value)).hexdigest()


def source_digest(source: str) -> str:
    if type(source) is not str:
        raise TypeError("source must be Unicode text")
    # Strict encoding rejects lone surrogate code points instead of hashing
    # implementation-specific surrogate escapes.
    return sha256(source.encode("utf-8", errors="strict")).hexdigest()


def _ids(values: Sequence[str], field: str) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)):
        raise TypeError(f"{field} must be an explicit list/tuple")
    out = tuple(values)
    if any(type(x) is not str or not x.strip() for x in out):
        raise ValueError(f"{field} contains a missing or invalid ID")
    if len(set(out)) != len(out):
        raise ValueError(f"{field} contains duplicate IDs")
    return out


@dataclass(frozen=True)
class Anchor:
    source_hash: str
    start: int
    end: int
    quote: str
    prefix: str = ""
    suffix: str = ""
    offset_unit: str = "unicode_codepoint"

    def __post_init__(self):
        if self.offset_unit != "unicode_codepoint":
            raise ValueError("unsupported offset unit")
        if type(self.start) is not int or type(self.end) is not int:
            raise TypeError("coordinates must be integer Unicode codepoint offsets")
        if self.start < 0 or self.end <= self.start:
            raise ValueError("invalid nonempty half-open range")
        if type(self.quote) is not str or not self.quote.strip():
            raise ValueError("anchor quote must contain visible non-whitespace text")
        if self.end - self.start != len(self.quote):
            raise ValueError("quote length does not match half-open range")
        if len(self.source_hash) != 64:
            raise ValueError("source hash must be a SHA-256 hex digest")


@dataclass(frozen=True)
class VersionedSelection:
    course_id: str
    fragment_id: str
    fragment_version: str
    resource_id: str
    source_hash: str
    catalogue_hash: str
    candidate_ids: tuple[str, ...]
    proposal_ids: tuple[str, ...]
    selected_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    policy_version: str
    parent_version: str | None = None

    def __post_init__(self):
        for name in ("course_id", "fragment_id", "fragment_version", "resource_id",
                     "source_hash", "catalogue_hash", "policy_version"):
            value = getattr(self, name)
            if type(value) is not str or not value.strip():
                raise ValueError(f"{name} is required")
        c = _ids(self.candidate_ids, "candidate_ids")
        p = _ids(self.proposal_ids, "proposal_ids")
        s = _ids(self.selected_ids, "selected_ids")
        e = _ids(self.evidence_ids, "evidence_ids")
        if not set(p) <= set(c):
            raise ValueError("parent proposal escapes immutable candidate boundary")
        if not set(s) <= set(p):
            raise ValueError("filtered selection escapes immutable parent proposal")
        # Explicit empty candidate/proposal/selection/evidence layers are valid.
        object.__setattr__(self, "candidate_ids", c)
        object.__setattr__(self, "proposal_ids", p)
        object.__setattr__(self, "selected_ids", s)
        object.__setattr__(self, "evidence_ids", e)

    @property
    def version_id(self) -> str:
        # Evidence is an independent, append-only record set. Its membership
        # must not rewrite the immutable selection contract identity.
        value = asdict(self)
        value.pop("evidence_ids")
        return digest(value)


def resolve_anchor(source: str, anchor: Anchor,
                   current_source_hash: str | None = None, *,
                   allow_rebind: bool = False,
                   old_source: str | None = None) -> tuple[int, int]:
    """Validate a stored anchor or mechanically relocate it with explicit proof.

    A relocation proves a unique quote/context location only. It does not prove
    semantic support. If content changed, the caller must provide the archived
    old source so the old position can be verified before relocation.
    """
    actual = source_digest(source)
    if current_source_hash is not None and current_source_hash != actual:
        raise ValueError("current source hash does not match trusted source")
    if actual == anchor.source_hash:
        if not (0 <= anchor.start < anchor.end <= len(source)):
            raise ValueError("anchor coordinates are outside the source")
        if source[anchor.start:anchor.end] != anchor.quote:
            raise ValueError("stored position does not match exact quote")
        if anchor.prefix and not source[:anchor.start].endswith(anchor.prefix):
            raise ValueError("stored prefix does not match source")
        if anchor.suffix and not source[anchor.end:].startswith(anchor.suffix):
            raise ValueError("stored suffix does not match source")
        return anchor.start, anchor.end

    if not allow_rebind:
        raise ValueError("source differs from anchor version; explicit rebind required")
    if old_source is None or source_digest(old_source) != anchor.source_hash:
        raise ValueError("rebind requires the verified archived old source")
    if not (0 <= anchor.start < anchor.end <= len(old_source)):
        raise ValueError("old anchor coordinates are outside the archived source")
    if old_source[anchor.start:anchor.end] != anchor.quote:
        raise ValueError("old anchor is invalid in its archived source")
    if anchor.prefix and not old_source[:anchor.start].endswith(anchor.prefix):
        raise ValueError("old anchor context is invalid")
    if anchor.suffix and not old_source[anchor.end:].startswith(anchor.suffix):
        raise ValueError("old anchor context is invalid")
    hits = []
    pos = 0
    while True:
        i = source.find(anchor.quote, pos)
        if i < 0:
            break
        j = i + len(anchor.quote)
        if anchor.prefix and not source[:i].endswith(anchor.prefix):
            pos = i + 1
            continue
        if anchor.suffix and not source[j:].startswith(anchor.suffix):
            pos = i + 1
            continue
        hits.append((i, j))
        pos = i + 1
    if len(hits) != 1:
        raise ValueError(f"anchor is ambiguous or absent ({len(hits)} matches)")
    return hits[0]


@dataclass(frozen=True)
class NodeResult:
    key: str
    value: Any
    value_hash: str
    dependencies: tuple[tuple[str, str, str], ...]
    recomputed: bool
    rebound: bool = False


class DependencyGraph:
    """Typed dependency DAG with implementation-aware keys and output cutoff.

    Dependencies are named input-node IDs. Every computed node must have an
    explicit implementation and configuration version. Cache values are
    copied on write/read so caller mutation cannot poison durable semantics.
    """
    def __init__(self, dependencies: Mapping[str, tuple[str, ...]]):
        if not isinstance(dependencies, Mapping) or not dependencies:
            raise ValueError("dependency graph must be a nonempty mapping")
        self.dependencies = {k: tuple(v) for k, v in dependencies.items()}
        if any(type(n) is not str or not n.strip() for n in self.dependencies):
            raise ValueError("invalid node identity")
        for node, deps in self.dependencies.items():
            if len(set(deps)) != len(deps):
                raise ValueError(f"duplicate dependency edge for {node}")
            unknown = set(deps) - set(self.dependencies)
            if unknown:
                raise ValueError(f"unknown dependencies for {node}: {sorted(unknown)}")
        try:
            self.order = tuple(TopologicalSorter(self.dependencies).static_order())
        except CycleError as exc:
            raise ValueError("computation dependency cycle") from exc
        self.cache: dict[str, Any] = {}
        self.current: dict[str, NodeResult] = {}

    def evaluate(self, inputs: Mapping[str, Any],
                 functions: Mapping[str, Callable[..., Any]], *,
                 snapshot: str,
                 implementation_versions: Mapping[str, str],
                 config_versions: Mapping[str, str] | None = None,
                 logical_ids: Mapping[str, str] | None = None,
                 dependency_roles: Mapping[str, Sequence[str]] | None = None,
                 scope: str = "default",
                 exact_wires: Mapping[str, str] | None = None) -> dict[str, NodeResult]:
        if not snapshot or not scope:
            raise ValueError("snapshot and cache scope are required")
        configs = config_versions or {}
        logical = logical_ids or {}
        roles = dependency_roles or {}
        wires = exact_wires or {}
        for n in self.order:
            deps = self.dependencies[n]
            if not deps:
                if n not in inputs:
                    raise KeyError(f"missing source input {n}")
                value = deepcopy(inputs[n])
                dep_refs: tuple[tuple[str, str, str], ...] = ()
                key = digest({"node": n, "logical_id": logical.get(n, n),
                              "input_hash": digest(value), "scope": scope,
                              "snapshot": snapshot})
                recomputed = False
            else:
                if n not in functions:
                    raise KeyError(f"missing computation for {n}")
                impl = implementation_versions.get(n)
                config = configs.get(n, "config-v1")
                if type(impl) is not str or not impl.strip() or type(config) is not str or not config.strip():
                    raise ValueError(f"explicit implementation/config version required for {n}")
                node_roles = tuple(roles.get(n, tuple(f"arg:{i}" for i in range(len(deps)))))
                if len(node_roles) != len(deps) or len(set(node_roles)) != len(node_roles):
                    raise ValueError(f"dependency roles do not match edges for {n}")
                dep_refs = tuple((role, logical.get(d, d), self.current[d].value_hash)
                                 for role, d in zip(node_roles, deps))
                key = digest({"node_type": n, "logical_id": logical.get(n, n),
                              "implementation": impl, "configuration": config,
                              "dependencies": dep_refs, "scope": scope,
                              "wire_hash": wires.get(n)})
                if key in self.cache:
                    value = deepcopy(self.cache[key])
                    recomputed = False
                else:
                    value = functions[n](*(deepcopy(self.current[d].value) for d in deps))
                    self.cache[key] = deepcopy(value)
                    recomputed = True
            vh = digest(value)
            old = self.current.get(n)
            rebound = bool(old and old.value_hash == vh and old.dependencies == dep_refs and old.key != key)
            self.current[n] = NodeResult(key, deepcopy(value), vh, dep_refs, recomputed, rebound)
        return deepcopy(self.current)
