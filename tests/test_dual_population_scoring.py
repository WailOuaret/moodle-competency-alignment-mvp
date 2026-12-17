"""Regression tests for UTC dual scoring populations (347 vs 432)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
P1 = ROOT / "runs/benchmarks/P1_LBG_MVP"


def _load_jsonl(path: Path) -> dict[str, dict]:
    rows = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                rows[r["fragment_id"]] = r
    return rows


def _pred_ids(row: dict | None) -> set[str]:
    if not row:
        return set()
    if row.get("valid") is False and (
        str(row.get("condition_id", "")).startswith("M-")
        or "bm25-mistral" in str(row.get("condition_id", "")).lower()
        or row.get("status") == "INVALID"
    ):
        return set()
    if row.get("valid") is False and row.get("request_failed"):
        return set()
    out = set()
    for s in row.get("selected") or []:
        cid = s.get("idnumber") or s.get("competency_id")
        if cid:
            out.add(str(cid))
    return out


def _score(ids, gold, validated):
    tp = fp = fn = 0
    for fid in ids:
        g = set(gold.get(fid) or [])
        p = _pred_ids(validated.get(fid))
        tp += len(p & g)
        fp += len(p - g)
        fn += len(g - p)
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    return tp, fp, fn, prec, rec, f1


@pytest.fixture(scope="module")
def utc_gold():
    path = P1 / "LBG_ollama_mistral_K10/gold.json"
    if not path.exists():
        pytest.skip("UTC gold cache missing")
    gold = json.loads(path.read_text())
    assert len(gold) == 432
    pos = [fid for fid, g in gold.items() if g]
    assert len(pos) == 347
    return gold, sorted(gold.keys()), sorted(pos)


@pytest.mark.parametrize(
    "system,k,path_rel,pop,exp_tp,exp_fp,exp_fn,exp_f1,atol",
    [
        (
            "AARECO",
            10,
            "LBG_ollama_mistral_K10/validated.jsonl",
            "347",
            55,
            150,
            297,
            0.19748653500897667,
            1e-12,
        ),
        (
            "LBG",
            10,
            "LBG_upstream_mistral_K10/validated.jsonl",
            "347",
            113,
            258,
            239,
            0.31258644536652835,
            1e-12,
        ),
        (
            "AARECO",
            10,
            "LBG_ollama_mistral_K10/validated.jsonl",
            "432",
            None,
            None,
            None,
            0.179153,
            5e-4,
        ),
        (
            "LBG",
            10,
            "LBG_upstream_mistral_K10/validated.jsonl",
            "432",
            None,
            None,
            None,
            0.274939,
            5e-4,
        ),
        (
            "AARECO",
            5,
            "LBG_ollama_mistral_K5/validated.jsonl",
            "347",
            65,
            137,
            287,
            0.23465703971119137,
            1e-12,
        ),
        (
            "LBG",
            5,
            "LBG_upstream_mistral_K5/validated.jsonl",
            "347",
            111,
            180,
            241,
            0.3452566096423017,
            1e-12,
        ),
        (
            "LBG",
            5,
            "LBG_upstream_mistral_K5/validated.jsonl",
            "432",
            111,
            254,
            241,
            0.309623,
            5e-4,
        ),
    ],
)
def test_known_tp_fp_fn_and_f1(
    utc_gold, system, k, path_rel, pop, exp_tp, exp_fp, exp_fn, exp_f1, atol
):
    gold, all_ids, pos_ids = utc_gold
    path = P1 / path_rel
    if not path.exists():
        pytest.skip(f"missing {path}")
    val = _load_jsonl(path)
    ids = pos_ids if pop == "347" else all_ids
    tp, fp, fn, _p, _r, f1 = _score(ids, gold, val)
    if exp_tp is not None:
        assert (tp, fp, fn) == (exp_tp, exp_fp, exp_fn)
    assert abs(f1 - exp_f1) <= atol


def test_empty_gold_fps_explain_432_vs_347_gap(utc_gold):
    gold, all_ids, pos_ids = utc_gold
    val = _load_jsonl(P1 / "LBG_ollama_mistral_K10/validated.jsonl")
    tp347, fp347, fn347, _, _, f1_347 = _score(pos_ids, gold, val)
    tp432, fp432, fn432, _, _, f1_432 = _score(all_ids, gold, val)
    assert tp347 == tp432
    assert fn347 == fn432
    assert fp432 > fp347
    assert f1_432 < f1_347
    # Extra FPs come only from empty-gold fragments
    extra = 0
    for fid in all_ids:
        if gold.get(fid):
            continue
        extra += len(_pred_ids(val.get(fid)))
    assert fp432 - fp347 == extra


def test_delta_sign_stable_across_populations(utc_gold):
    gold, all_ids, pos_ids = utc_gold
    a = _load_jsonl(P1 / "LBG_ollama_mistral_K10/validated.jsonl")
    l = _load_jsonl(P1 / "LBG_upstream_mistral_K10/validated.jsonl")
    for ids in (pos_ids, all_ids):
        _, _, _, _, _, fa = _score(ids, gold, a)
        _, _, _, _, _, fl = _score(ids, gold, l)
        assert fl > fa
