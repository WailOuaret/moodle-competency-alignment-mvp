#!/usr/bin/env python3
"""Corrected ID-keyed F2 precision filtering: artifact verification, nested OOF training, and full-dev freezing.

Reproduces the corrected UTC417 grouped OOF results (Dec 13 update, Sec. 2 unnumbered table) bit-for-bit:
  - B-LBG-C matched baseline: TP=269, FP=449, FN=76, P=0.3747, R=0.7797, micro-F1=0.5061
  - B-LBG-C + corrected F2:   TP=259, FP=255, FN=86, P=0.5039, R=0.7507, micro-F1=0.6030267753
    Delta = +0.0969 [0.0639, 0.1351] (20,000-draw paired group bootstrap, seed 20261209)
  - B-EF matched baseline:    TP=247, FP=440, FN=98, P=0.3595, R=0.7159, micro-F1=0.4787
  - B-EF + corrected F2:      TP=236, FP=275, FN=109, P=0.4618, R=0.6841, micro-F1=0.5514
    Delta = +0.0727 [0.0429, 0.1074]

Also verifies the frozen full-dev model artifact:
  artifacts/f2/AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json
  Expected SHA-256: cd1f946595ecbf50352c7dd0dc8ded9350daf92f0e2c909356d39b538cfb8edf

Historical scikit-learn GroupKFold note:
  The original nested CV ran on scikit-learn 1.9.1 (also verified identically on 1.10.0).
  When multiple course groups share the exact same item count, older scikit-learn releases
  (e.g. <= 1.8) may break GroupKFold ties differently. Using data/splits/utc417_fold_locks.json
  guarantees identical outer fold assignments across scikit-learn versions, while fresh
  GroupKFold(5) reproduces them directly on scikit-learn >= 1.9.1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import warnings
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import sklearn
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from moodle_competency.f2_rank_features import (  # noqa: E402
    CONTRACT,
    FEATURES,
    MODEL_NAME,
    RANKERS,
    CompetencyRanking,
    FrozenF2,
    feature_row,
)

EXPECTED_ARTIFACT_SHA256 = "cd1f946595ecbf50352c7dd0dc8ded9350daf92f0e2c909356d39b538cfb8edf"
DEFAULT_ARTIFACT = REPO_ROOT / "artifacts" / "f2" / "AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json"
DEFAULT_FOLD_LOCKS = REPO_ROOT / "data" / "splits" / "utc417_fold_locks.json"

ARCHIVED_RANKER_KEYS = {
    "bm25": "CR0-BM25-BILINGUAL",
    "lbg_bm25": "CR0-LBG-BM25-BILINGUAL",
    "tfidf": "CR-TFIDF-BILINGUAL",
    "e5": "CR1-E5-BILINGUAL",
    "bge": "CR2-BGE-M3-CLS-adapter-BILINGUAL",
    "rrf_e5": "CR3-RRF-BM25-E5-BILINGUAL",
    "rrf_bge": "CR4-RRF-BM25-BGE-CLS-adapter-BILINGUAL",
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _estimator(c: float):
    return make_pipeline(
        SimpleImputer(strategy="median", add_indicator=True),
        StandardScaler(),
        LogisticRegression(
            C=c,
            max_iter=1000,
            class_weight="balanced",
            solver="liblinear",
            random_state=17,
        ),
    )


def _fit_estimator(c: float, X: np.ndarray, y: np.ndarray):
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=FutureWarning)
        return _estimator(c).fit(X, y)


def apply_graph(selected: set[str], ontology: dict[str, Any]) -> set[str]:
    """December sequential immediate-child parent drop rule."""
    result = set(selected)
    for cid, record in ontology.items():
        if cid in result and not result.isdisjoint(record.get("neighbors", {}).get("children", [])):
            result.remove(cid)
    return result


def _counts(pred: dict[str, set[str]], refs: dict[str, set[str]]) -> tuple[int, int, int]:
    pred_pairs = {(iid, cid) for iid, values in pred.items() for cid in values}
    ref_pairs = {(iid, cid) for iid, values in refs.items() for cid in values}
    return len(pred_pairs & ref_pairs), len(pred_pairs - ref_pairs), len(ref_pairs - pred_pairs)


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else 0.0
    return p, r, f1


def _paired_bootstrap_utc(
    method: dict[str, set[str]],
    base: dict[str, set[str]],
    refs: dict[str, set[str]],
    group_for: dict[str, str],
    *,
    draws: int = 20000,
    seed: int = 20261209,
) -> dict[str, Any]:
    members: dict[str, list[str]] = defaultdict(list)
    for iid in refs:
        members[group_for[iid]].append(iid)
    groups = sorted(members)
    group_counts = [
        tuple(_counts({iid: m[iid] for iid in members[g]}, {iid: refs[iid] for iid in members[g]}) for m in (method, base))
        for g in groups
    ]
    rng = random.Random(seed)
    diffs = []
    for _ in range(draws):
        draw = [group_counts[rng.randrange(len(groups))] for _ in groups]
        totals = np.sum(draw, axis=0)
        diffs.append(_prf(*totals[0])[2] - _prf(*totals[1])[2])
    lo, hi = np.quantile(diffs, [0.025, 0.975]).tolist()
    return {
        "delta_micro_f1": _prf(*_counts(method, refs))[2] - _prf(*_counts(base, refs))[2],
        "ci95": [float(lo), float(hi)],
        "draws": draws,
        "seed": seed,
        "groups": len(groups),
    }


def verify_artifact(artifact_path: Path = DEFAULT_ARTIFACT) -> dict[str, Any]:
    """Verify SHA-256, schema, threshold, and deterministic decision parity of the frozen F2 artifact."""
    actual_sha = sha256_file(artifact_path)
    if actual_sha != EXPECTED_ARTIFACT_SHA256:
        raise ValueError(f"SHA-256 mismatch: got {actual_sha}, expected {EXPECTED_ARTIFACT_SHA256}")
    frozen = FrozenF2.load(artifact_path, EXPECTED_ARTIFACT_SHA256)
    if abs(frozen.threshold - 0.40) > 1e-12:
        raise ValueError(f"Unexpected threshold: {frozen.threshold}")

    catalogue = tuple(f"C{i:02d}" for i in range(1, 23))
    comp = {
        "label_en": "Linear Equations",
        "description": "Solve linear equations in one variable and isolate unknown terms.",
    }
    src_text = "Solve linear equations in one variable by isolating the unknown term on one side."
    rk_hi: dict[str, CompetencyRanking] = {}
    rk_lo: dict[str, CompetencyRanking] = {}
    for name in RANKERS:
        hi_top = 8.0 if "bm25" in name else (0.032 if "rrf" in name else 0.80)
        lo_bot = 0.0 if "bm25" in name else (0.024 if "rrf" in name else 0.05)
        span = hi_top - lo_bot
        hi_scores = {cid: hi_top - span * (idx / 21.0) for idx, cid in enumerate(catalogue)}
        lo_scores = {cid: hi_top - span * (idx / 21.0) for idx, cid in enumerate(reversed(catalogue))}
        rk_hi[name] = CompetencyRanking(catalogue, hi_scores, catalogue)
        rk_lo[name] = CompetencyRanking(tuple(reversed(catalogue)), lo_scores, catalogue)
    row_hi = feature_row(src_text, "C01", comp, rk_hi)
    row_lo = feature_row("Unrelated administrative schedule notice.", "C01", comp, rk_lo)
    probs = frozen.probabilities([row_hi, row_lo])
    p_hi, p_lo = float(probs[0]), float(probs[1])
    if not (p_hi >= frozen.threshold and p_lo < frozen.threshold):
        raise AssertionError(f"Parity check failed: p_hi={p_hi}, p_lo={p_lo}, threshold={frozen.threshold}")
    return {
        "artifact_path": str(artifact_path),
        "model": MODEL_NAME,
        "contract": CONTRACT,
        "sha256": actual_sha,
        "sha256_verified": True,
        "n_features": len(FEATURES),
        "threshold": frozen.threshold,
        "parity_p_high": round(p_hi, 6),
        "parity_keep_high": bool(p_hi >= frozen.threshold),
        "parity_p_low": round(p_lo, 6),
        "parity_keep_low": bool(p_lo >= frozen.threshold),
    }


def _fit_inner_grid(
    X: np.ndarray,
    y: np.ndarray,
    groups: np.ndarray,
    train: np.ndarray,
    meta: list[dict[str, Any]],
    refs: dict[str, set[str]],
    onto: dict[str, Any],
    base_map: dict[str, dict[str, set[str]]],
) -> tuple[float, float, float, list[list[str]]]:
    """Exact 4-fold inner GroupKFold selection over C in {0.1, 1, 10} and threshold in {0.30..0.70}."""
    train_items = {meta[i]["item_id"] for i in train}
    train_refs = {i: refs[i] for i in train_items}
    train_bases = {arm: {i: p.get(i, set()) for i in train_items} for arm, p in base_map.items()}
    inner = GroupKFold(4)
    gg = groups[train]
    inner_splits = list(inner.split(train, y[train], gg))
    # Verify strict group disjointness across every inner fold
    inner_val_groups: list[list[str]] = []
    for a, b in inner_splits:
        tr_g = set(gg[a].tolist())
        va_g = set(gg[b].tolist())
        if not tr_g.isdisjoint(va_g):
            raise AssertionError(f"Inner GroupKFold leakage detected: {tr_g & va_g}")
        inner_val_groups.append(sorted(va_g))

    candidates = []
    for c in (0.1, 1.0, 10.0):
        oof = np.full(len(train), np.nan)
        for a, b in inner_splits:
            tr, va = train[a], train[b]
            m = _fit_estimator(c, X[tr], y[tr])
            oof[b] = m.predict_proba(X[va])[:, list(m.classes_).index(1)]
        for t in (0.30, 0.40, 0.50, 0.60, 0.70):
            ds = []
            for base in train_bases.values():
                pred = {k: set(v) for k, v in base.items()}
                for idx_i, ok in zip(train, oof >= t):
                    iid, cid = meta[idx_i]["item_id"], meta[idx_i]["candidate_id"]
                    if cid in pred.get(iid, set()) and not ok:
                        pred[iid].discard(cid)
                post = {iid: apply_graph(pred.get(iid, set()), onto) for iid in train_refs}
                ds.append(_prf(*_counts(post, train_refs))[2])
            key = (float(np.mean(ds)), -c, -abs(t - 0.5))
            candidates.append((key, c, t))
    best_key, best_c, best_t = max(candidates, key=lambda z: z[0])
    return best_c, best_t, float(best_key[0]), inner_val_groups


def reproduce_utc417_f2(
    utc_dir: Path,
    *,
    fold_locks_path: Path = DEFAULT_FOLD_LOCKS,
    artifact_path: Path = DEFAULT_ARTIFACT,
    retrain_full_dev: bool = False,
    out_model: Path | None = None,
) -> dict[str, Any]:
    """Reproduce corrected ID-keyed UTC417 F2 nested OOF (Dec 13 update, Sec. 2) and optionally verify full-dev refit."""
    items = {r["item_id"]: r for r in _load_jsonl(utc_dir / "PREDICTOR_ITEMS.jsonl")}
    bilingual = {r["item_id"]: r for r in _load_jsonl(utc_dir / "RANKINGS_BILINGUAL.jsonl")}
    onto = json.loads((utc_dir / "ONTOLOGY.json").read_text(encoding="utf-8"))
    refs = {k: set(v) for k, v in json.loads((utc_dir / "REFERENCES.scoring_only.json").read_text(encoding="utf-8")).items()}
    locks = json.loads(fold_locks_path.read_text(encoding="utf-8"))
    group_map: dict[str, str] = locks["group_map"]
    fold_lock_rows = next(row["folds"] for row in locks["folds"] if row["feature_set"] == "F2_rank_plus_source_features")
    fold_lock = {r["fold"]: r for r in fold_lock_rows}

    catalogue = tuple(sorted(onto))
    meta: list[dict[str, Any]] = []
    X_rows: list[tuple[float, ...]] = []
    for iid, item in items.items():
        ledger = bilingual[iid]
        maps = {
            name: CompetencyRanking.from_score_vector(ledger["rankings"][key], catalogue, ledger["scores"][key], catalogue)
            for name, key in ARCHIVED_RANKER_KEYS.items()
        }
        for cid in ledger["rankings"][ARCHIVED_RANKER_KEYS["bge"]]:
            X_rows.append(feature_row(item["text"], cid, onto[cid], maps))
            meta.append({"item_id": iid, "group_id": item["group_id"], "candidate_id": cid})

    X = np.asarray(X_rows, dtype=np.float64)
    group_for = {iid: group_map[item["group_id"]] for iid, item in items.items()}
    groups = np.asarray([group_for[r["item_id"]] for r in meta])
    y = np.asarray([int(r["candidate_id"] in refs[r["item_id"]]) for r in meta])

    inner_bases: dict[str, dict[str, set[str]]] = defaultdict(dict)
    for row in _load_jsonl(utc_dir / "SOURCE_GRAPH_LEDGER.jsonl"):
        if row.get("arm") in ("T_R0", "J_LEGACY"):
            inner_bases[row["arm"]][row["item_id"]] = {
                cid for cid, entry in (row.get("evidence") or {}).items() if entry.get("accept") and entry.get("spans")
            }

    # Build exact outer folds from locked fold assignments & verify live GroupKFold(5) parity
    splits: list[tuple[np.ndarray, np.ndarray]] = []
    locked_outer_sets: list[set[str]] = []
    for fold_num in range(1, 6):
        test_g = set(fold_lock[fold_num]["test_groups"])
        locked_outer_sets.append(test_g)
        te = np.flatnonzero(np.isin(groups, list(test_g)))
        tr = np.flatnonzero(~np.isin(groups, list(test_g)))
        if not set(groups[tr].tolist()).isdisjoint(set(groups[te].tolist())):
            raise AssertionError(f"Outer fold {fold_num} group leakage detected")
        splits.append((tr, te))

    live_outer_sets = [set(groups[te].tolist()) for _, te in GroupKFold(5).split(X, y, groups)]
    outer_matches_live_sklearn = sorted(map(sorted, live_outer_sets)) == sorted(map(sorted, locked_outer_sets))

    oof_prob = np.full(len(y), np.nan)
    oof_thr = np.full(len(y), np.nan)
    fold_summary = []
    for fold_num, (tr, te) in enumerate(splits, 1):
        c, thr, inner_f1, inner_val_groups = _fit_inner_grid(X, y, groups, tr, meta, refs, onto, inner_bases)
        m = _fit_estimator(c, X[tr], y[tr])
        oof_prob[te] = m.predict_proba(X[te])[:, 1]
        oof_thr[te] = thr
        fold_summary.append(
            {
                "fold": fold_num,
                "C": c,
                "threshold": thr,
                "inner_mean_f1": round(inner_f1, 6),
                "n_inner_folds": len(inner_val_groups),
                "inner_val_groups": inner_val_groups,
            }
        )

    score_index = {(r["item_id"], r["candidate_id"]): i for i, r in enumerate(meta)}
    historical_legacy = {
        (r["base_arm"], r["item_id"]): set(r["accepted"])
        for r in _load_jsonl(utc_dir / "MATCHED_FILTERED_RECORDS.jsonl")
        if r.get("feature_set") == "F2_rank_plus_source_features"
    }

    arms_out: dict[str, Any] = {}
    preds_by_arm: dict[str, dict[str, dict[str, set[str]]]] = {
        arm: {"matched_baseline": {}, "corrected": {}, "historical_legacy_pre_fix": {}} for arm in ("B-LBG-C", "B-EF")
    }
    for row in _load_jsonl(utc_dir / "PREDICTIONS.jsonl"):
        arm = row["arm"]
        if arm not in preds_by_arm:
            continue
        iid = row["item_id"]
        before = {a["id"] for a in row["record"]["associations"] if a.get("pre_graph")}
        base = apply_graph(before, onto)
        sel = {cid for cid in before if oof_prob[score_index[iid, cid]] >= oof_thr[score_index[iid, cid]]}
        after = apply_graph(sel, onto)
        preds_by_arm[arm]["matched_baseline"][iid] = base
        preds_by_arm[arm]["corrected"][iid] = after
        preds_by_arm[arm]["historical_legacy_pre_fix"][iid] = historical_legacy[(arm, iid)]

    for arm in ("B-LBG-C", "B-EF"):
        arm_res: dict[str, Any] = {}
        for label in ("matched_baseline", "corrected", "historical_legacy_pre_fix"):
            tp, fp, fn = _counts(preds_by_arm[arm][label], refs)
            p, r, f1 = _prf(tp, fp, fn)
            arm_res[label] = {"tp": tp, "fp": fp, "fn": fn, "p": round(p, 6), "r": round(r, 6), "f1": round(f1, 10)}
        arm_res["corrected_minus_baseline"] = _paired_bootstrap_utc(
            preds_by_arm[arm]["corrected"],
            preds_by_arm[arm]["matched_baseline"],
            refs,
            group_for,
            draws=20000,
            seed=20261209,
        )
        arms_out[arm] = arm_res

    result: dict[str, Any] = {
        "n_items": len(items),
        "n_pairs": len(y),
        "n_groups": len(set(groups)),
        "sklearn_version": sklearn.__version__,
        "outer_cv_matches_live_sklearn_groupkfold": outer_matches_live_sklearn,
        "folds": fold_summary,
        "arms": arms_out,
    }

    if retrain_full_dev:
        c_full, thr_full, inner_full, inner_full_groups = _fit_inner_grid(
            X, y, groups, np.arange(len(y)), meta, refs, onto, inner_bases
        )
        m_full = _fit_estimator(c_full, X, y)
        imp, sc, clf = list(m_full.named_steps.values())
        frozen = FrozenF2.load(artifact_path, EXPECTED_ARTIFACT_SHA256)
        max_prob_err = float(np.max(np.abs(frozen.probabilities(X) - m_full.predict_proba(X)[:, 1])))
        result["full_dev_retrain_vs_frozen"] = {
            "C": c_full,
            "threshold": thr_full,
            "inner_mean_f1": round(inner_full, 6),
            "inner_val_groups": inner_full_groups,
            "max_abs_probability_diff": max_prob_err,
            "exact_parity_within_1e12": max_prob_err <= 1e-12,
        }
        if out_model is not None:
            weights = {
                "model": MODEL_NAME,
                "feature_contract": CONTRACT,
                "features": list(FEATURES),
                "threshold": thr_full,
                "imputer": {
                    "strategy": imp.strategy,
                    "add_indicator": imp.add_indicator,
                    "statistics": imp.statistics_.tolist(),
                    "indicator_features": imp.indicator_.features_.tolist(),
                },
                "scaler": {
                    "mean": sc.mean_.tolist(),
                    "scale": sc.scale_.tolist(),
                    "var": sc.var_.tolist(),
                    "with_mean": sc.with_mean,
                    "with_std": sc.with_std,
                    "n_samples_seen": int(sc.n_samples_seen_),
                },
                "classifier": {
                    "coef": clf.coef_[0].tolist(),
                    "intercept": float(clf.intercept_[0]),
                    "classes": m_full.classes_.tolist(),
                    "C": c_full,
                    "solver": clf.solver,
                    "max_iter": clf.max_iter,
                    "class_weight": clf.class_weight,
                    "random_state": clf.random_state,
                    "tol": clf.tol,
                },
                "missing_input_policy": "reject incomplete and non-finite feature vectors",
            }
            out_model.parent.mkdir(parents=True, exist_ok=True)
            out_model.write_text(json.dumps(weights, indent=2) + "\n", encoding="utf-8")

    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Corrected F2 artifact verification, UTC417 OOF reproduction, and full-dev retraining.")
    parser.add_argument("--verify-artifact", action="store_true", help="Verify frozen F2 JSON SHA-256 and deterministic parity.")
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--utc417-dir", type=Path, default=None, help="Directory containing authorized UTC417 dataset files.")
    parser.add_argument("--fold-locks", type=Path, default=DEFAULT_FOLD_LOCKS)
    parser.add_argument("--retrain-full-dev", action="store_true", help="Refit full-dev model and verify <=1e-12 parity with frozen artifact.")
    parser.add_argument("--out-model", type=Path, default=None, help="Optional output path to save retrained model JSON.")
    args = parser.parse_args()

    out: dict[str, Any] = {}
    if args.verify_artifact or args.utc417_dir is None:
        out["artifact_verification"] = verify_artifact(args.artifact)
    if args.utc417_dir is not None:
        out["utc417_oof"] = reproduce_utc417_f2(
            args.utc417_dir,
            fold_locks_path=args.fold_locks,
            artifact_path=args.artifact,
            retrain_full_dev=args.retrain_full_dev,
            out_model=args.out_model,
        )
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
