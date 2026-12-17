"""Explicitly named experimental (shadow) corrected-F2 filter for the runtime.

Configuration ``AARECO_F2_SCORE_BY_COMPETENCY_ID_V1_EXPERIMENTAL_SHADOW``:

* loads only the hash-locked corrected JSON artifact (the legacy joblib cannot load);
* computes the 22-feature row for every parent proposal with ID-keyed scores;
* keeps a proposal only if it has a validated exact anchor AND probability >= the
  locked threshold (removal only; never adds an association);
* applies the sequential immediate-child graph rule on official typed parent edges
  (catalogue iterated in ascending ID order unless an explicit order is supplied).

The F2 probability is a development-fitted ranking signal, not a calibrated
probability of educational correctness. Teacher decisions are never created here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Mapping, Sequence

from moodle_competency.f2_rank_features import CONTRACT, FEATURES, MODEL_NAME, FrozenF2, feature_row
from moodle_competency.f2_rankers import RankerSuite, ranking_fingerprint

CONFIG_NAME = "AARECO_F2_SCORE_BY_COMPETENCY_ID_V1_EXPERIMENTAL_SHADOW"
POLICY_VERSION = "aareco-corrected-f2-shadow-v1"
GRAPH_POLICY = "december-sequential-immediate-child-v1"
LOCKED_MODEL_SHA256 = "cd1f946595ecbf50352c7dd0dc8ded9350daf92f0e2c909356d39b538cfb8edf"


def sha(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def sequential_graph(selected: set[str], children: Mapping[str, Sequence[str]], order: Sequence[str]) -> set[str]:
    kept = set(selected)
    for cid in order:
        if cid in kept and any(child in kept for child in children.get(cid, ())):
            kept.discard(cid)
    return kept


@dataclass(frozen=True)
class FragmentDecision:
    fragment_id: str
    proposal_ids: tuple[str, ...]
    evidence_valid_ids: tuple[str, ...]
    f2_kept_ids: tuple[str, ...]
    selected_ids: tuple[str, ...]
    rows: tuple[dict, ...]
    ranking_fingerprints: dict = field(default_factory=dict)

    def record(self, *, model_sha256: str, threshold: float, tfidf_batch: str) -> dict:
        return {"config": CONFIG_NAME, "policy_version": POLICY_VERSION, "contract": CONTRACT, "model": MODEL_NAME,
                "model_sha256": model_sha256, "threshold": threshold, "graph_policy": GRAPH_POLICY,
                "tfidf_batch_fingerprint": tfidf_batch, "fragment_id": self.fragment_id,
                "proposal_ids": list(self.proposal_ids), "evidence_valid_ids": list(self.evidence_valid_ids),
                "f2_kept_ids": list(self.f2_kept_ids), "selected_ids": list(self.selected_ids), "rows": list(self.rows),
                "ranking_fingerprints": self.ranking_fingerprints,
                "scope": "experimental shadow recommendation; not a teacher decision; not calibrated"}


class CorrectedF2Filter:
    def __init__(self, model_path: Path, expected_sha256: str, suite_factory, *, locked_sha256: str = LOCKED_MODEL_SHA256):
        # locked_sha256 is overridden only by synthetic test fixtures; settings never pass it.
        if expected_sha256 != locked_sha256:
            raise ValueError("experimental runtime accepts only the locked corrected F2 artifact")
        self.model = FrozenF2.load(Path(model_path), expected_sha256)
        self.model_sha256 = expected_sha256
        self._suite_factory = suite_factory

    def decide(self, fragments: Mapping[str, str], catalogue: Mapping[str, Mapping[str, object]],
               proposals: Mapping[str, Sequence[str]], evidence_valid: Mapping[str, set[str]],
               children: Mapping[str, Sequence[str]], graph_order: Sequence[str] | None = None) -> tuple[dict[str, FragmentDecision], str]:
        if set(fragments) != set(proposals) or set(fragments) != set(evidence_valid):
            raise ValueError("fragment coverage mismatch between sources, proposals and evidence")
        ids = set(catalogue)
        for fid in fragments:
            if not set(proposals[fid]) <= ids or len(set(proposals[fid])) != len(proposals[fid]):
                raise ValueError("proposal outside catalogue or duplicated")
            if not set(evidence_valid[fid]) <= set(proposals[fid]):
                raise ValueError("evidence-valid set escapes the parent proposal")
        if any(not set(v) <= ids for v in children.values()) or not set(children) <= ids:
            raise ValueError("graph edge outside catalogue")
        order = tuple(graph_order) if graph_order is not None else tuple(sorted(ids))
        if set(order) != ids:
            raise ValueError("graph order must cover the catalogue exactly")
        suite: RankerSuite = self._suite_factory(catalogue)
        rankings, batch = suite.rank(fragments)
        out: dict[str, FragmentDecision] = {}
        for fid, text in fragments.items():
            proposal = tuple(sorted(proposals[fid]))
            rows, kept = [], set()
            if proposal:
                matrix = [feature_row(text, cid, catalogue[cid], rankings[fid]) for cid in proposal]
                probs = self.model.probabilities(matrix)
                for cid, vector, p in zip(proposal, matrix, probs):
                    keep = bool(p >= self.model.threshold)
                    kept.add(cid) if keep else None
                    rows.append({"competency_id": cid, "features": dict(zip(FEATURES, vector)), "feature_sha256": sha(list(vector)),
                                 "probability": float(p), "keep": keep})
            admissible = kept & set(evidence_valid[fid])
            selected = sequential_graph(admissible, children, order)
            assert selected <= admissible <= set(proposal)
            out[fid] = FragmentDecision(fid, proposal, tuple(sorted(evidence_valid[fid])), tuple(sorted(kept)),
                                        tuple(sorted(selected)), tuple(rows),
                                        {name: ranking_fingerprint(r) for name, r in rankings[fid].items()})
        return out, batch
