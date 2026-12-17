"""Exact, auditable maintenance frontiers layered on the P456 ledger contract.

This module plans work; it never decides semantic correctness or authorizes a
model prediction.  Review transfer is possible only when the caller supplies
equal, complete review-subject fingerprints under the same policy epoch.
"""
from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
from hashlib import sha256
from typing import Iterable, Mapping

from .core import canonical, digest


@dataclass(frozen=True)
class NodeSpec:
    node_id: str
    dependencies: tuple[str, ...]
    implementation: str
    configuration: str
    negative_dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class NodeState:
    key: str
    value_hash: str
    value: object


@dataclass(frozen=True)
class Frontier:
    recompute: tuple[str, ...]
    reuse: tuple[str, ...]
    removed: tuple[str, ...]
    review_obligations: tuple[str, ...]
    retained_decisions: tuple[str, ...]


@dataclass(frozen=True)
class Evaluation:
    frontier: Frontier
    states: Mapping[str, NodeState]
    actions: Mapping[str, str]


def dependency_order(specs: Iterable[NodeSpec]) -> tuple[NodeSpec, ...]:
    """Validate typed positive and negative dependency edges and return order."""
    items = tuple(specs)
    by_id = {s.node_id: s for s in items}
    if len(by_id) != len(items) or not items:
        raise ValueError("node IDs must be unique and graph nonempty")
    for s in items:
        if not s.node_id or not s.implementation or not s.configuration:
            raise ValueError("node identity, implementation and configuration are required")
        edges = (*s.dependencies, *s.negative_dependencies)
        if len(edges) != len(set(edges)):
            raise ValueError("duplicate positive/negative dependency")
        if set(edges) - by_id.keys():
            raise ValueError(f"unknown dependency for {s.node_id}")
    ordered: list[NodeSpec] = []
    pending = set(by_id)
    while pending:
        ready = sorted(n for n in pending
                       if not (set(by_id[n].dependencies) | set(by_id[n].negative_dependencies)) & pending)
        if not ready:
            raise ValueError("computation dependency cycle")
        ordered.extend(by_id[n] for n in ready)
        pending.difference_update(ready)
    return tuple(ordered)


def node_key(spec: NodeSpec, inputs: Mapping[str, str], prior: Mapping[str, NodeState], *,
             scope: str) -> str:
    if not scope:
        raise ValueError("scope required")
    refs = {}
    for dep in spec.dependencies:
        if dep not in prior:
            raise ValueError(f"missing positive dependency result: {dep}")
        refs["+" + dep] = prior[dep].value_hash
    for dep in spec.negative_dependencies:
        # Negative dependencies are keyed even when absent (absence is a value).
        refs["-" + dep] = inputs.get(dep, "ABSENT")
    for name, value in inputs.items():
        if name == spec.node_id:
            refs["input:" + name] = value
    return digest({"node": spec.node_id, "impl": spec.implementation,
                   "config": spec.configuration, "scope": scope,
                   "dependencies": refs})


def plan_frontier(specs: Iterable[NodeSpec], old_states: Mapping[str, NodeState],
                  new_inputs: Mapping[str, str], *, scope: str,
                  old_review_subjects: Mapping[str, str],
                  new_review_subjects: Mapping[str, str],
                  active_decisions: Iterable[str],
                  policy_epoch: str) -> Frontier:
    """Compute exact changed node and review frontiers for a fixed DAG/policy.

    `review_subjects` are complete canonical hashes over source, catalogue,
    candidates, evidence, graph, policy and authorization scope.  Hash equality
    is transfer eligibility only; it cannot grant or publish a decision.
    """
    if not policy_epoch:
        raise ValueError("policy epoch required")
    ordered = dependency_order(specs)
    next_states: dict[str, NodeState] = {}
    recompute, reuse = [], []
    for spec in ordered:
        k = node_key(spec, new_inputs, next_states, scope=scope)
        old = old_states.get(spec.node_id)
        if old and old.key == k:
            next_states[spec.node_id] = old
            reuse.append(spec.node_id)
        else:
            # This is a planned recomputation, not a fabricated result. Caller
            # must execute node and persist actual output before commit.
            next_states[spec.node_id] = NodeState(k, "PENDING", None)
            recompute.append(spec.node_id)
    removed = sorted(set(old_states) - {s.node_id for s in ordered})
    obligations, retained = [], []
    for association in sorted(set(active_decisions)):
        before = old_review_subjects.get(association)
        after = new_review_subjects.get(association)
        if before is not None and before == after:
            retained.append(association)
        else:
            obligations.append(association)
    return Frontier(tuple(recompute), tuple(reuse), tuple(removed),
                    tuple(obligations), tuple(retained))


def evaluate_frontier(specs: Iterable[NodeSpec], input_values: Mapping[str, object],
                      functions: Mapping[str, object], old_states: Mapping[str, NodeState],
                      *, scope: str, old_review_subjects: Mapping[str, str] | None = None,
                      new_review_subjects: Mapping[str, str] | None = None,
                      active_decisions: Iterable[str] = (), policy_epoch: str = "review-v1") -> Evaluation:
    """Execute the declared graph with exact reuse and output early cutoff.

    All positive and negative edges are evaluated. A changed dependency key
    invokes its node; if output bytes are identical, descendants may still
    reuse because their keys use the verified output hash, not the upstream key.
    """
    ordered = dependency_order(specs)
    current: dict[str, NodeState] = {}
    actions: dict[str, str] = {}
    for spec in ordered:
        deps = (*spec.dependencies, *spec.negative_dependencies)
        missing = set(deps) - current.keys()
        if missing:
            raise ValueError(f"dependencies must be in topological closure for {spec.node_id}: {sorted(missing)}")
        if not deps:
            if spec.node_id not in input_values:
                raise ValueError(f"missing leaf input {spec.node_id}")
            value = deepcopy(input_values[spec.node_id])
            key = digest({"node": spec.node_id, "kind": "input", "scope": scope,
                          "value_hash": digest(value)})
            previous = old_states.get(spec.node_id)
            if previous is not None and previous.key == key:
                current[spec.node_id] = deepcopy(previous)
                actions[spec.node_id] = "REUSE"
                continue
        else:
            impl, config = spec.implementation, spec.configuration
            refs = {"positive": {n: current[n].value_hash for n in spec.dependencies},
                    "negative": {n: current[n].value_hash for n in spec.negative_dependencies}}
            key = digest({"node": spec.node_id, "implementation": impl,
                          "configuration": config, "scope": scope, "dependencies": refs})
            previous = old_states.get(spec.node_id)
            if previous is not None and previous.key == key:
                current[spec.node_id] = deepcopy(previous)
                actions[spec.node_id] = "REUSE"
                continue
            fn = functions.get(spec.node_id)
            if not callable(fn):
                raise ValueError(f"missing node computation {spec.node_id}")
            value = fn({n: deepcopy(current[n].value) for n in deps})
        vh = digest(value)
        previous = old_states.get(spec.node_id)
        action = "REBIND" if previous is not None and previous.value_hash == vh else "RECOMPUTE"
        current[spec.node_id] = NodeState(key, vh, deepcopy(value))
        actions[spec.node_id] = action
    removed = tuple(sorted(set(old_states) - set(current)))
    recompute = tuple(n for n in current if actions[n] in {"RECOMPUTE", "REBIND"})
    reuse = tuple(n for n in current if actions[n] == "REUSE")
    obligations, retained = [], []
    old_subjects = old_review_subjects or {}
    new_subjects = new_review_subjects or {}
    for association in sorted(set(active_decisions)):
        if old_subjects.get(association) is not None and old_subjects.get(association) == new_subjects.get(association):
            retained.append(association)
        else:
            obligations.append(association)
    frontier = Frontier(recompute, reuse, removed, tuple(obligations), tuple(retained))
    return Evaluation(frontier, current, actions)


def change_record(*, scope: str, parent_version: str | None, new_version: str,
                  event_hash: str, frontier: Frontier, reasons: Mapping[str, str],
                  node_hashes: Mapping[str, str], policy_epoch: str,
                  association_reasons: Mapping[str, str] | None = None) -> dict:
    """Create a deterministic, independently hashable change certificate."""
    if not all((scope, new_version, policy_epoch)):
        raise ValueError("certificate scope, version and policy epoch are required")
    affected = sorted(set(frontier.review_obligations) | set(frontier.retained_decisions))
    association_reasons = dict(association_reasons or {})
    if set(reasons) != set(affected):
        raise ValueError("every review obligation/retained association needs exactly one reason")
    record = {
        "schema": "aareco-change-record-v1", "scope": scope,
        "parent_version": parent_version, "new_version": new_version,
        "event_hash": event_hash, "policy_epoch": policy_epoch,
        "computation_frontier": {"recompute": list(frontier.recompute),
                                 "reuse": list(frontier.reuse),
                                 "removed": list(frontier.removed)},
        "review_frontier": {"obligations": list(frontier.review_obligations),
                            "eligible_retained": list(frontier.retained_decisions)},
        "reasons": dict(sorted(reasons.items())),
        "association_changes": dict(sorted(association_reasons.items())),
        "node_hashes": dict(sorted(node_hashes.items())),
    }
    record["record_hash"] = sha256(canonical(record)).hexdigest()
    return record


def verify_change_record(record: Mapping) -> bool:
    if type(record) is not dict or record.get("schema") != "aareco-change-record-v1":
        return False
    body = dict(record)
    claimed = body.pop("record_hash", None)
    return isinstance(claimed, str) and sha256(canonical(body)).hexdigest() == claimed


def bind_committed_version(record: Mapping, version_id: str) -> dict:
    """Bind a pre-commit plan to the CAS-assigned immutable snapshot ID."""
    if not verify_change_record(record) or not version_id:
        raise ValueError("cannot bind malformed plan or empty committed version")
    out = dict(record)
    out.pop("record_hash")
    if out.get("new_version") not in {"PENDING", version_id}:
        raise ValueError("plan is already bound to a different version")
    out["new_version"] = version_id
    out["record_hash"] = sha256(canonical(out)).hexdigest()
    return out
