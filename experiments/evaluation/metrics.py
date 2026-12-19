"""Exact micro-F1 and paired cluster bootstrap metrics for the December 13 evaluations."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

import numpy as np


def prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f = 2 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else 0.0
    return p, r, f


def counts(pred: Iterable[str], ref: Iterable[str]) -> tuple[int, int, int]:
    p, r = set(pred), set(ref)
    return len(p & r), len(p - r), len(r - p)


def per_item_counts(
    preds: Mapping[str, Iterable[str]],
    refs: Mapping[str, Iterable[str]],
    items: Iterable[str],
) -> dict[str, tuple[int, int, int]]:
    return {i: counts(preds.get(i, ()), refs.get(i, ())) for i in items}


def pooled(c: Mapping[str, tuple[int, int, int]], items: Iterable[str]) -> tuple[int, int, int]:
    tp = sum(c[i][0] for i in items)
    fp = sum(c[i][1] for i in items)
    fn = sum(c[i][2] for i in items)
    return tp, fp, fn


def paired_bootstrap(
    ca: Mapping[str, tuple[int, int, int]],
    cb: Mapping[str, tuple[int, int, int]],
    clusters: Mapping[str, str],
    *,
    draws: int = 20000,
    seed: int = 20261213,
) -> tuple[float, float, float, float]:
    """Paired cluster bootstrap for micro-F1 difference (A - B).

    Resamples clusters with replacement (preserving cluster multiplicity), pools TP/FP/FN per draw,
    and returns (point_diff, ci95_low, ci95_high, p_gt0).
    """
    cl = sorted({clusters[i] for i in ca})
    idx = {c: k for k, c in enumerate(cl)}
    A = np.zeros((len(cl), 3))
    B = np.zeros((len(cl), 3))
    for i in ca:
        A[idx[clusters[i]]] += ca[i]
        B[idx[clusters[i]]] += cb[i]

    def f1_vec(M: np.ndarray) -> np.ndarray:
        tp, fp, fn = M[..., 0], M[..., 1], M[..., 2]
        d = 2 * tp + fp + fn
        return np.where(d > 0, 2 * tp / np.where(d > 0, d, 1), 0.0)

    point = float(f1_vec(A.sum(0)) - f1_vec(B.sum(0)))
    rng = np.random.default_rng(seed)
    w = np.zeros((draws, len(cl)))
    picks = rng.integers(0, len(cl), size=(draws, len(cl)))
    for k in range(len(cl)):
        np.add.at(w, (np.arange(draws), picks[:, k]), 1)
    diff = f1_vec(w @ A) - f1_vec(w @ B)
    lo, hi = np.percentile(diff, [2.5, 97.5])
    return point, float(lo), float(hi), float((diff > 0).mean())


def score_predictions(
    preds: Mapping[str, Iterable[str]],
    refs: Mapping[str, Iterable[str]],
) -> dict[str, float | int]:
    """Compute micro TP/FP/FN/precision/recall/micro_f1 over all reference item IDs."""
    items = sorted(refs)
    c = per_item_counts(preds, refs, items)
    tp, fp, fn = pooled(c, items)
    p, r, f1 = prf(tp, fp, fn)
    return {
        "n_items": len(items),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(p, 6),
        "recall": round(r, 6),
        "micro_f1": round(f1, 6),
    }
