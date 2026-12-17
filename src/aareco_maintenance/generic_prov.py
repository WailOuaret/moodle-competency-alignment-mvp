"""Independent generic provenance/support-count scheduler (G-PROV baseline).

It deliberately does not call AARECO-D's typed graph or frontier planner.
State is reconstructible from immutable association/evidence rows after restart.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json


def canonical_hash(value):
    wire = json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(wire).hexdigest()


def support_index(evidence_rows):
    """Map association keys to distinct evidence support identities."""
    supports = defaultdict(set)
    for item in evidence_rows:
        key = (item["fragment_id"], item["competency_id"])
        supports[key].add(item["evidence_id"])
    return {k: tuple(sorted(v)) for k, v in sorted(supports.items())}


def replace_fragment(old_rows, fragment_id, new_rows):
    """Return support counts after a fragment-local replacement delta."""
    before = Counter({k: len(v) for k, v in support_index(old_rows).items()})
    retained = [r for r in old_rows if r["fragment_id"] != fragment_id]
    after_rows = retained + list(new_rows)
    after = Counter({k: len(v) for k, v in support_index(after_rows).items()})
    removed = sorted(k for k, n in before.items() if n and not after[k])
    added = sorted(k for k, n in after.items() if n and not before[k])
    return after_rows, {"counts": {f"{f}:{c}": n for (f,c),n in sorted(after.items())},
                        "added": [f"{f}:{c}" for f,c in added],
                        "removed": [f"{f}:{c}" for f,c in removed]}


def generic_review_subject(*, source_hash, catalogue_hash, candidate_hash,
                           evidence_hash, graph_hash, policy_epoch, scope):
    """Generic complete provenance subject used by this adversarial control."""
    return canonical_hash({"source": source_hash, "catalogue": catalogue_hash,
        "candidate": candidate_hash, "evidence": evidence_hash,
        "graph": graph_hash, "policy": policy_epoch, "scope": scope})


def generic_delta(old_support, new_support):
    """Independent relational set/count difference, no AARECO-D planner use."""
    old = {k: set(v) for k,v in old_support.items()}
    new = {k: set(v) for k,v in new_support.items()}
    keys = sorted(set(old) | set(new))
    name = lambda k: f"{k[0]}:{k[1]}" if isinstance(k, tuple) else str(k)
    return {"support_increments": {name(k): len(new.get(k,set()) - old.get(k,set())) for k in keys},
            "support_decrements": {name(k): len(old.get(k,set()) - new.get(k,set())) for k in keys},
            "active_before": sorted(name(k) for k,v in old.items() if v),
            "active_after": sorted(name(k) for k,v in new.items() if v)}
