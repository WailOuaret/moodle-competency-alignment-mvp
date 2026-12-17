"""Predictor-side feature contract for the separately versioned AARECO research F2."""

from dataclasses import dataclass
import hashlib
import json
from math import isfinite
from numbers import Real
from pathlib import Path
import re
from types import MappingProxyType
from typing import Mapping, Sequence

import numpy as np
from scipy.special import expit

CONTRACT = "aareco-f2-score-by-competency-id-v1"
MODEL_NAME = "AARECO_F2_SCORE_BY_COMPETENCY_ID_V1"
RANKERS = ("bm25", "lbg_bm25", "tfidf", "e5", "bge", "rrf_e5", "rrf_bge")
FEATURES = tuple(f"{ranker}_{kind}" for ranker in RANKERS for kind in ("reciprocal_rank", "score")) + (
    "source_profile_jaccard", "source_coverage", "label_hit", "source_token_count",
    "profile_token_count", "best_sentence_overlap", "top3_sentence_overlap", "sentence_label_coverage",
)
_WORD = re.compile(r"\w+", re.UNICODE)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass(frozen=True, init=False)
class CompetencyRanking:
    """Full-catalogue ranking with independently keyed scores."""

    ranked_ids: tuple[str, ...]
    scores_by_id: Mapping[str, float]
    ranks_by_id: Mapping[str, int]

    def __init__(self, ranked_ids: Sequence[str], scores_by_id: Mapping[str, float], catalogue_ids: Sequence[str]):
        if isinstance(ranked_ids, (str, bytes)) or isinstance(catalogue_ids, (str, bytes)):
            raise ValueError("expected sequences of competency IDs")
        expected = set(catalogue_ids)
        order = tuple(ranked_ids)
        if not expected or len(expected) != len(catalogue_ids) or any(not isinstance(cid, str) or not cid.strip() for cid in expected):
            raise ValueError("catalogue IDs must be nonempty and unique")
        if len(order) != len(expected) or set(order) != expected or set(scores_by_id) != expected:
            raise ValueError("ranking and scores must cover every catalogue ID exactly once")
        scores = {}
        for cid, score in scores_by_id.items():
            if isinstance(score, bool) or not isinstance(score, Real) or not isfinite(score):
                raise ValueError(f"non-finite or non-numeric score for {cid}")
            scores[cid] = float(score)
        if order != tuple(sorted(expected, key=lambda cid: (-scores[cid], cid))):
            raise ValueError("rank order must follow descending score and ascending competency ID")
        object.__setattr__(self, "ranked_ids", order)
        object.__setattr__(self, "scores_by_id", MappingProxyType(scores))
        object.__setattr__(self, "ranks_by_id", MappingProxyType({cid: i for i, cid in enumerate(order, 1)}))

    @classmethod
    def from_score_vector(cls, ranked_ids: Sequence[str], score_ids: Sequence[str],
                          scores: Sequence[float], catalogue_ids: Sequence[str]) -> "CompetencyRanking":
        """Import an archive vector whose writer declared a separate score order."""
        if isinstance(score_ids, (str, bytes)) or len(score_ids) != len(scores) or len(set(score_ids)) != len(score_ids):
            raise ValueError("score vector requires one explicit ID per value")
        return cls(ranked_ids, dict(zip(score_ids, scores)), catalogue_ids)


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold()))


def source_features(source: str, entry: Mapping[str, object]) -> tuple[float, ...]:
    """Preserve P123's lexical formulas and profile field semantics."""
    label = entry.get("label_en", entry.get("label", ""))
    description = entry.get("description", "")
    if not isinstance(label, str) or not isinstance(description, str):
        raise ValueError("competency label and description must be strings")
    fields = [label]
    for field in ("label_fr", "aliases_en", "aliases_fr"):
        values = entry.get(field)
        if isinstance(values, str):
            fields.append(values)
        elif isinstance(values, list):
            if any(not isinstance(value, str) for value in values):
                raise ValueError("aliases must be strings")
            fields.extend(values)
        elif values is not None:
            raise ValueError("invalid alias field")
    fields.append(description)
    labels, profile, source_tokens = _tokens(label), _tokens(" ".join(fields)), _tokens(source)
    sentences = [_tokens(part) for part in _SENTENCE_BREAK.split(source) if part.strip()]
    overlaps = [len(profile & sentence) / max(1, len(profile)) for sentence in sentences]
    top = sorted(overlaps, reverse=True)[:3]
    shared = len(source_tokens & profile)
    return (
        shared / max(1, len(source_tokens)),  # Historical feature name uses the source denominator.
        shared / max(1, len(profile)), float(bool(labels & source_tokens)), len(source_tokens), len(profile),
        max(top, default=0.0), float(np.mean(top)) if top else 0.0,
        sum(bool(labels & sentence) for sentence in sentences) / max(1, len(sentences)),
    )


def feature_row(source: str, competency_id: str, competency: Mapping[str, object],
                rankings: Mapping[str, CompetencyRanking]) -> tuple[float, ...]:
    """Build one feature row with no access to development or external labels."""
    if set(rankings) != set(RANKERS):
        raise ValueError("all seven declared rankers are required")
    catalogue = rankings[RANKERS[0]].scores_by_id.keys()
    if competency_id not in catalogue or any(ranking.scores_by_id.keys() != catalogue for ranking in rankings.values()):
        raise ValueError("competency and rankers must share one full catalogue")
    retrieval = tuple(value for name in RANKERS for value in (
        1 / rankings[name].ranks_by_id[competency_id], rankings[name].scores_by_id[competency_id],
    ))
    return (*retrieval, *source_features(source, competency))


@dataclass(frozen=True)
class FrozenF2:
    """Load a specifically requested, hash-locked research estimator artifact."""

    threshold: float
    mean: tuple[float, ...]
    scale: tuple[float, ...]
    coefficients: tuple[float, ...]
    intercept: float

    @classmethod
    def load(cls, path: Path, expected_sha256: str) -> "FrozenF2":
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != expected_sha256:
            raise ValueError("fitted artifact hash differs from its lock")
        record = json.loads(payload)
        if (record["model"] != MODEL_NAME or record["feature_contract"] != CONTRACT
                or tuple(record["features"]) != FEATURES or record["classifier"]["classes"] != [0, 1]
                or record["imputer"]["strategy"] != "median" or record["imputer"]["add_indicator"] is not True
                or record["imputer"]["indicator_features"] != [] or record["scaler"]["with_mean"] is not True
                or record["scaler"]["with_std"] is not True):
            raise ValueError("incompatible corrected F2 model contract")
        threshold = record["threshold"]
        intercept = record["classifier"]["intercept"]
        mean, scale, coef = (tuple(values) for values in (
            record["scaler"]["mean"], record["scaler"]["scale"], record["classifier"]["coef"],
        ))
        if (not all(len(values) == len(FEATURES) for values in (mean, scale, coef))
                or not all(isfinite(x) for x in (*mean, *scale, *coef, intercept))
                or not 0 < threshold < 1 or any(x <= 0 for x in scale)):
            raise ValueError("invalid corrected F2 model parameters")
        return cls(threshold, mean, scale, coef, intercept)

    def probabilities(self, feature_rows: Sequence[Sequence[float]]) -> np.ndarray:
        values = np.asarray(feature_rows, dtype=np.float64)
        if values.ndim != 2 or values.shape[1] != len(FEATURES) or not np.isfinite(values).all():
            raise ValueError("expected complete finite corrected F2 feature rows")
        return expit(((values - self.mean) / self.scale) @ self.coefficients + self.intercept)
