import hashlib
import json
import math

import pytest

from moodle_competency.f2_rank_features import (
    CONTRACT, FEATURES, MODEL_NAME, RANKERS, CompetencyRanking, FrozenF2, feature_row, source_features,
)


def test_legacy_vector_resolves_scores_by_canonical_id():
    result = CompetencyRanking.from_score_vector(["b", "a"], ["a", "b"], [0.2, 0.9], ["a", "b"])
    assert result.scores_by_id == {"a": 0.2, "b": 0.9}
    assert result.ranks_by_id == {"a": 2, "b": 1}


def test_mapping_insertion_order_does_not_supply_rank():
    result = CompetencyRanking(["b", "a"], {"a": 0.2, "b": 0.9}, ["b", "a"])
    assert result.ranked_ids == ("b", "a")
    with pytest.raises(TypeError):
        result.scores_by_id["b"] = 0.1


def test_ranked_id_order_cannot_be_used_to_rebind_a_canonical_vector():
    with pytest.raises(ValueError, match="descending"):
        CompetencyRanking.from_score_vector(["b", "a"], ["b", "a"], [0.2, 0.9], ["a", "b"])


def test_ties_require_ascending_canonical_ids():
    result = CompetencyRanking(["a", "b"], {"b": 1.0, "a": 1.0}, ["b", "a"])
    assert result.ranked_ids == ("a", "b")
    with pytest.raises(ValueError, match="ascending"):
        CompetencyRanking(["b", "a"], {"b": 1.0, "a": 1.0}, ["b", "a"])


@pytest.mark.parametrize("score", [math.nan, math.inf, -math.inf, True, "1"])
def test_invalid_score_cannot_enter_f2(score):
    with pytest.raises(ValueError, match="non-finite or non-numeric"):
        CompetencyRanking(["a"], {"a": score}, ["a"])


def test_missing_extra_or_duplicate_ids_are_rejected():
    for ordered, scores, catalogue in (
        (["a"], {"a": 0.5}, ["a", "b"]),
        (["a", "b"], {"a": 0.5, "b": 0.4, "c": 0.3}, ["a", "b"]),
        (["a", "a"], {"a": 0.5, "b": 0.4}, ["a", "b"]),
        (["a"], {"a": 0.5}, ["a", "a"]),
    ):
        with pytest.raises(ValueError):
            CompetencyRanking(ordered, scores, catalogue)
    with pytest.raises(ValueError, match="explicit ID"):
        CompetencyRanking.from_score_vector(["b", "a"], ["a", "a"], [0.2, 0.9], ["a", "b"])


def test_each_rank_score_pair_and_feature_order_are_preserved():
    rankers = {name: CompetencyRanking(["b", "a"], {"a": float(i), "b": i + 1.0}, ["a", "b"])
               for i, name in enumerate(RANKERS)}
    row = feature_row("Example pressure", "a", {"label": "Pressure"}, rankers)
    assert len(row) == len(FEATURES) == 22
    assert row[:14:2] == (0.5,) * 7
    assert row[1:14:2] == tuple(range(7))


def test_casefold_unicode_profile_and_historical_containment_denominator():
    values = source_features("ÉQUATION Straße. Variable x²!", {"label_en": "Équation", "aliases_fr": ["STRASSE"], "description": "x²"})
    assert values == (0.75, 1, 1, 4, 3, 2 / 3, 0.5, 0.5)


def test_requires_exact_ranker_set_and_single_catalogue():
    rankers = {name: CompetencyRanking(["a"], {"a": 0.5}, ["a"]) for name in RANKERS}
    missing = {name: r for name, r in rankers.items() if name != "bge"}
    with pytest.raises(ValueError, match="seven"):
        feature_row("text", "a", {"label": "text"}, missing)
    rankers["bge"] = CompetencyRanking(["a", "b"], {"a": 0.5, "b": 0.2}, ["a", "b"])
    with pytest.raises(ValueError, match="one full catalogue"):
        feature_row("text", "a", {"label": "text"}, rankers)


def test_empty_source_and_false_label_do_not_invent_matches():
    assert source_features("", {"label_en": "Énergie"}) == (0, 0, 0, 0, 1, 0, 0, 0)


def test_fitted_model_requires_exact_hash_contract_and_finite_inputs(tmp_path):
    artifact = tmp_path / "model.json"
    record = {"model": MODEL_NAME, "feature_contract": CONTRACT, "features": FEATURES, "threshold": 0.4,
              "classifier": {"classes": [0, 1], "coef": [1] + [0] * 21, "intercept": 0.0},
              "imputer": {"strategy": "median", "add_indicator": True, "indicator_features": []},
              "scaler": {"with_mean": True, "with_std": True, "mean": [0] * 22, "scale": [1] * 22}}
    payload = json.dumps(record).encode()
    artifact.write_bytes(payload)
    frozen = FrozenF2.load(artifact, hashlib.sha256(payload).hexdigest())
    assert frozen.probabilities([[0] * 22]).tolist() == [0.5]
    assert frozen.probabilities([[2] + [0] * 21])[0] > frozen.threshold
    with pytest.raises(ValueError, match="hash"):
        FrozenF2.load(artifact, "0" * 64)
    with pytest.raises(ValueError, match="finite"):
        frozen.probabilities([[math.nan] + [0] * 21])
