"""Deterministic fixture tests for the experimental corrected-F2 shadow runtime.

Synthetic catalogue, synthetic hash-locked model and stub dense encoders only;
no private data, no network, no model weights.
"""

import hashlib
import json
import random
from types import SimpleNamespace

import numpy as np
import pytest

from aareco_maintenance.store import Ledger
from moodle_competency.f2_rank_features import CONTRACT, FEATURES, MODEL_NAME
from moodle_competency.f2_rankers import DenseEncoders, RankerSuite
from moodle_competency.f2_runtime import POLICY_VERSION, CorrectedF2Filter, sequential_graph
from service.config import ConfigurationError, load_settings
from service.maintenance_runtime import MaintenanceRuntime

LABEL_HIT = FEATURES.index("label_hit")
CATALOGUE = {
    "alg": {"label": "Equation algebra", "description": "Manipulate algebraic expressions."},
    "alg.lin": {"label": "Linear equation", "description": "Solve linear equations in one variable."},
    "geo": {"label": "Geometry", "description": "Angles, shapes and areas."},
    "stat": {"label": "Statistics", "description": "Summaries of data such as the mean."},
}
CHILDREN = {"alg": ["alg.lin"]}


def stub(texts):
    out = np.zeros((len(texts), 64), dtype=np.float32)
    for i, text in enumerate(texts):
        for j in range(len(text) - 2):
            out[i, int(hashlib.sha256(text[j:j + 3].lower().encode()).hexdigest(), 16) % 64] += 1
    norms = np.linalg.norm(out, axis=1, keepdims=True)
    return out / np.where(norms == 0, 1, norms)


ENCODERS = DenseEncoders(stub, stub, stub)


@pytest.fixture
def model(tmp_path):
    coef = [0.0] * len(FEATURES)
    coef[LABEL_HIT] = 10.0
    record = {"model": MODEL_NAME, "feature_contract": CONTRACT, "features": list(FEATURES), "threshold": 0.4,
              "classifier": {"classes": [0, 1], "coef": coef, "intercept": -5.0},
              "imputer": {"strategy": "median", "add_indicator": True, "indicator_features": []},
              "scaler": {"with_mean": True, "with_std": True, "mean": [0.0] * 22, "scale": [1.0] * 22}}
    path = tmp_path / "model.json"
    path.write_bytes(json.dumps(record).encode())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return CorrectedF2Filter(path, digest, lambda cat: RankerSuite(cat, ENCODERS), locked_sha256=digest)


TEXT = "Solve the linear equation 2x + 3 = 7 for x."


def test_runtime_rejects_unlocked_or_legacy_artifacts(tmp_path):
    legacy = tmp_path / "FINAL_F2_MODEL.private.joblib"
    legacy.write_bytes(b"\x80\x04legacy-pickle")
    digest = hashlib.sha256(legacy.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="locked corrected"):
        CorrectedF2Filter(legacy, digest, lambda cat: None)
    with pytest.raises(ValueError):
        CorrectedF2Filter(legacy, digest, lambda cat: None, locked_sha256=digest)


def test_filter_removes_only_and_applies_evidence_and_graph(model):
    decisions, _ = model.decide({"f1": TEXT}, CATALOGUE, {"f1": ["alg", "alg.lin", "geo", "stat"]},
                                {"f1": {"alg", "alg.lin", "stat"}}, CHILDREN)
    d = decisions["f1"]
    assert d.f2_kept_ids == ("alg", "alg.lin")          # label hits only
    assert d.selected_ids == ("alg.lin",)               # parent removed by immediate-child rule
    assert set(d.selected_ids) <= set(d.evidence_valid_ids) <= set(d.proposal_ids)
    assert [r["competency_id"] for r in d.rows] == ["alg", "alg.lin", "geo", "stat"]
    assert all(len(r["features"]) == 22 for r in d.rows)


def test_empty_selection_is_deny_all(model):
    decisions, _ = model.decide({"f1": TEXT}, CATALOGUE, {"f1": []}, {"f1": set()}, CHILDREN)
    assert decisions["f1"].selected_ids == () and decisions["f1"].rows == ()


@pytest.mark.parametrize("proposals,valid", [(["zzz"], set()), (["alg", "alg"], {"alg"}), (["alg"], {"geo"})])
def test_unknown_duplicate_or_escaping_ids_fail_closed(model, proposals, valid):
    with pytest.raises(ValueError):
        model.decide({"f1": TEXT}, CATALOGUE, {"f1": proposals}, {"f1": valid}, CHILDREN)


def test_catalogue_order_permutation_does_not_change_decisions(model):
    keys = list(CATALOGUE)
    random.Random(7).shuffle(keys)
    shuffled = {k: CATALOGUE[k] for k in reversed(keys)}
    a, _ = model.decide({"f1": TEXT}, CATALOGUE, {"f1": list(CATALOGUE)}, {"f1": set(CATALOGUE)}, CHILDREN)
    b, _ = model.decide({"f1": TEXT}, shuffled, {"f1": list(reversed(keys))}, {"f1": set(CATALOGUE)}, CHILDREN)
    assert a["f1"].rows == b["f1"].rows and a["f1"].selected_ids == b["f1"].selected_ids
    assert a["f1"].ranking_fingerprints == b["f1"].ranking_fingerprints


def test_scores_are_keyed_by_id_not_rank_position(model):
    suite = RankerSuite(CATALOGUE, ENCODERS)
    rankings, _ = suite.rank({"f1": TEXT})
    for ranking in rankings["f1"].values():
        ordered = [ranking.scores_by_id[c] for c in ranking.ranked_ids]
        assert ordered == sorted(ordered, reverse=True)
        assert set(ranking.scores_by_id) == set(CATALOGUE)


def test_tfidf_batch_is_an_explicit_dependency(model):
    _, one = model.decide({"f1": TEXT}, CATALOGUE, {"f1": []}, {"f1": set()}, CHILDREN)
    _, two = model.decide({"f1": TEXT, "f2": "Find the mean of 3, 5 and 7."}, CATALOGUE,
                          {"f1": [], "f2": []}, {"f1": set(), "f2": set()}, CHILDREN)
    assert one != two


def test_unicode_source_and_graph_helper():
    assert sequential_graph({"a", "b", "c"}, {"a": ["b"], "b": ["c"]}, ["a", "b", "c"]) == {"c"}
    assert sequential_graph({"a", "b"}, {"a": ["b"]}, ["b", "a"]) == {"b"}


def test_settings_require_named_mode_model_path_and_hash():
    assert load_settings({}).f2_mode == "off"
    with pytest.raises(ConfigurationError):
        load_settings({"ALIGNMENT_F2_MODE": "corrected-experimental-shadow"})
    with pytest.raises(ConfigurationError):
        load_settings({"ALIGNMENT_F2_MODE": "legacy"})
    s = load_settings({"ALIGNMENT_F2_MODE": "corrected-experimental-shadow", "ALIGNMENT_F2_MODEL_PATH": "m.json",
                       "ALIGNMENT_F2_MODEL_SHA256": "a" * 64})
    assert s.f2_mode == "corrected-experimental-shadow" and s.f2_model_sha256 == "a" * 64


def _analysis(text):
    return {'analysis_id': 'analysis-1', 'backend': 'ollama', 'model': 'fixture-model', 'prompt_version': 'p123-v1',
            'fragments': [{'fragment_id': 'fragment-1', 'text': text}],
            'retrieval': [{'fragment_id': 'fragment-1', 'candidates': [{'idnumber': c} for c in CATALOGUE]}],
            'validated_predictions': [{'fragment_id': 'fragment-1', 'valid': True, 'selected': [
                {'idnumber': 'alg', 'evidence': ['linear equation']}, {'idnumber': 'alg.lin', 'evidence': ['linear equation 2x + 3 = 7']},
                {'idnumber': 'stat', 'evidence': ['Solve']}, {'idnumber': 'geo', 'evidence': []}]}],
            'raw_responses': [{'fragment_id': 'fragment-1', 'parsed_response': {},
                               'predictor_input': {'fragment_text': text, 'prompt': text}}]}


def _catalogue():
    records = [{'idnumber': c, 'shortname': v['label'], 'description_text': v['description'],
                'parent_idnumber': 'alg' if c == 'alg.lin' else ''} for c, v in CATALOGUE.items()]
    return SimpleNamespace(idnumbers=set(CATALOGUE), records=records)


def test_persistent_shadow_runtime_separates_current_and_historical_policies(tmp_path, model):
    db = tmp_path / 'maintenance.sqlite'
    settings = SimpleNamespace(maintenance_key='test-maintenance-key-that-is-long', maintenance_db=db, f2_mode='off')
    request = SimpleNamespace(resource=SimpleNamespace(course_id='42', resource_id='moodle:page:7'))
    response = SimpleNamespace(analysis_id='analysis-1', manifest=SimpleNamespace(competency_catalogue_hash='sha256:cat'))
    legacy_runtime = MaintenanceRuntime(settings)
    shadow_runtime = MaintenanceRuntime(settings, f2_filter=model)
    assert POLICY_VERSION in shadow_runtime.epoch and POLICY_VERSION not in legacy_runtime.epoch

    first = legacy_runtime.persist(request, _analysis(TEXT), response, _catalogue(), 'req-1')
    second = shadow_runtime.persist(request, _analysis(TEXT), response, _catalogue(), 'req-2')
    assert second['idempotent'] == 'false' and second['version_id'] != first['version_id']
    third = shadow_runtime.persist(request, _analysis(TEXT), response, _catalogue(), 'req-3')
    assert third['idempotent'] == 'true' and third['version_id'] == second['version_id']

    group = 'moodle-resource:' + hashlib.sha256(b'42\0moodle:page:7').hexdigest()[:32]
    ledger = Ledger(db, trust_keys={shadow_runtime.ISSUER: shadow_runtime._key})
    try:
        assert ledger.verify(second['version_id'])['status'] == 'VERIFIED'
        snaps = {v: json.loads(p) for v, p in ledger.db.execute('select version_id, payload from snapshots')}
        old_sel, new_sel = snaps[first['version_id']]['selections'][0], snaps[second['version_id']]['selections'][0]
        assert old_sel['selected_ids'] == ['alg', 'alg.lin', 'geo', 'stat'] and old_sel['policy_version'] == legacy_runtime.epoch
        assert new_sel['proposal_ids'] == ['alg', 'alg.lin', 'geo', 'stat']
        assert new_sel['selected_ids'] == ['alg.lin'] and new_sel['policy_version'] == shadow_runtime.epoch
        state = snaps[second['version_id']]['maintenance_state']
        f2_state = state['node_states']['f2:fragment-1']['value']
        assert f2_state['model_sha256'] == model.model_sha256 and f2_state['selected_ids'] == ['alg.lin']
        evidence = ledger.db.execute('select payload from evidence').fetchall()
        competencies = [json.loads(p)['competency_id'] for (p,) in evidence]
        assert competencies.count('alg.lin') >= 1
        projection = ledger.effective_projection(group)
        assert projection['suggestions_by_fragment'] == {'fragment-1': ['alg.lin']}   # forward lookup
        assert projection['reverse'] == {}                                            # no teacher decisions invented
    finally:
        ledger.close()
    changed = shadow_runtime.persist(request, _analysis(TEXT + ' Then check it.'), response, _catalogue(), 'req-4')
    assert changed['idempotent'] == 'false' and changed['version_id'] != second['version_id']
