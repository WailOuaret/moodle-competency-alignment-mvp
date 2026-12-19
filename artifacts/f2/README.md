# Frozen Corrected F2 Precision Filter (`AARECO_F2_SCORE_BY_COMPETENCY_ID_V1`)

This directory contains the frozen, development-only corrected F2 filter used in the December 13, 2026 AARECO experiments.

## Artifact and Checksum

- **File:** `AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json`
- **SHA-256:** `cd1f946595ecbf50352c7dd0dc8ded9350daf92f0e2c909356d39b538cfb8edf`
- **Feature contract:** `aareco-f2-score-by-competency-id-v1`
- **Decision threshold:** `0.40` (keep proposal iff `p >= 0.40` AND exact source evidence is valid; removal-only, never adds competencies)
- **Lock metadata:** `CORRECTED_MODEL_LOCK.json`

Verify integrity:
```bash
sha256sum -c AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json.sha256
```

## Model Architecture and Hyperparameters

Fitted on the full UTC417 internal development panel (9,174 item-competency pairs across 417 fragments, 345 positive reference links, 23 duplicate-merged course groups) after correcting the competency-ID score join defect:

1. `SimpleImputer(strategy="median", add_indicator=True)` (0 missing-indicator columns on complete finite vectors; missing or non-finite inputs are rejected at inference time)
2. `StandardScaler(with_mean=True, with_std=True)`
3. `LogisticRegression(C=0.1, solver="liblinear", max_iter=1000, class_weight="balanced", random_state=17, tol=1e-4)`

The JSON file stores the exact fitted imputer statistics, scaler mean/scale/variance, logistic regression coefficients, and intercept so inference runs identically across Python/NumPy/scikit-learn versions without `joblib` pickle incompatibility.

## Complete Ordered 22-Feature Schema

| Index | Feature Name | Source |
|---:|---|---|
| 0–1 | `bm25_reciprocal_rank`, `bm25_score` | BM25 lexical ranker |
| 2–3 | `lbg_bm25_reciprocal_rank`, `lbg_bm25_score` | LBG-compatible BM25 lexical ranker |
| 4–5 | `tfidf_reciprocal_rank`, `tfidf_score` | Character n-gram (`char_wb` 2–5) TF-IDF ranker |
| 6–7 | `e5_reciprocal_rank`, `e5_score` | `intfloat/multilingual-e5-base` (revision `d128750597153bb5987e10b1c3493a34e5a4502a`) |
| 8–9 | `bge_reciprocal_rank`, `bge_score` | `BAAI/bge-m3` CLS embeddings (revision `5617a9f61b028005a4858fdac845db406aefb181`) |
| 10–11 | `rrf_e5_reciprocal_rank`, `rrf_e5_score` | Reciprocal Rank Fusion (`k=60`) of BM25 + E5 |
| 12–13 | `rrf_bge_reciprocal_rank`, `rrf_bge_score` | Reciprocal Rank Fusion (`k=60`) of BM25 + BGE-M3 |
| 14 | `source_profile_jaccard` | Token overlap `/ max(1, |source_tokens|)` (casefolded Unicode `\w+`) |
| 15 | `source_coverage` | Token overlap `/ max(1, |profile_tokens|)` |
| 16 | `label_hit` | `1.0` if competency label tokens intersect source tokens else `0.0` |
| 17 | `source_token_count` | Count of distinct source tokens |
| 18 | `profile_token_count` | Count of distinct competency profile tokens |
| 19 | `best_sentence_overlap` | Max sentence-level profile token coverage |
| 20 | `top3_sentence_overlap` | Mean of top-3 sentence-level profile token coverages |
| 21 | `sentence_label_coverage` | Fraction of source sentences matching any label token |

## Historical `0.6182` vs. Corrected `0.6030` and `GroupKFold` Tie-Ordering

- **Rank-to-competency-ID correction:** The earlier P123 implementation serialized score vectors in canonical ascending competency-ID order (`sorted(ontology)`) while indexing them by retrieval-ranked ID order during feature assembly, producing the historical legacy grouped-OOF micro-F1 of `0.6181818` (`TP=255, FP=225, FN=90`). Correcting the mapping via `CompetencyRanking.from_score_vector(...)` (`src/moodle_competency/f2_rank_features.py`) changed 60,707 score cells and yielded the verified corrected UTC417 grouped-OOF micro-F1 of **`0.6030267753`** (`TP=259, FP=255, FN=86`, `+0.0969` over the `0.5061147695` matched baseline). Never cite `0.6182` as the corrected model's score.
- **`scikit-learn` `GroupKFold` tie-ordering:** Historical training ran on `scikit-learn` `>= 1.9.1` (and verified identically on `1.10.0`), where `GroupKFold` uses `np.argsort(n_samples_per_group, kind="stable")[::-1]`. Under `scikit-learn 1.8.0`, `np.argsort` was unstable across tied group sizes, changing inner 4-fold partitions on all 5 outer folds. Always use `scikit-learn >= 1.9.1` or load the frozen outer fold splits in `data/splits/utc417_fold_locks.json`.

## Loading the Model in Python

```python
from pathlib import Path
from moodle_competency.f2_rank_features import FrozenF2

model = FrozenF2.load(
    Path("artifacts/f2/AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json"),
    expected_sha256="cd1f946595ecbf50352c7dd0dc8ded9350daf92f0e2c909356d39b538cfb8edf",
)
probs = model.probabilities(feature_matrix)
keep = [p >= model.threshold for p in probs]
```

Run the parity verification test:
```bash
pytest tests/research/test_f2_artifact_parity.py -q
```
