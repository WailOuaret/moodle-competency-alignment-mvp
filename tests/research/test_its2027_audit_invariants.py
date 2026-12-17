"""Regression tests for independently audited UTC432 invariants."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    not (ROOT / "runs/benchmarks/luyen_study/full432/AARECO_qwen3.5_4b_K5/gold.json").exists()
    or not (
        ROOT
        / "research/aareco_its2027_scientific_validation/05_NEW_2x2_PROMPT_LOCK/cell_predictions_ids.json"
    ).exists(),
    reason="Local UTC432 research campaign artifacts not present in clean checkout",
)


def test_gold_integrity_counts():
    gold = json.loads(
        (ROOT / "runs/benchmarks/luyen_study/full432/AARECO_qwen3.5_4b_K5/gold.json").read_text(
            encoding="utf-8"
        )
    )
    assert len(gold) == 432
    assert sum(len(v or []) for v in gold.values()) == 352
    assert sum(1 for v in gold.values() if not v) == 85
    assert len({fid.split(":", 1)[0] for fid in gold}) == 26


def test_constrained_lock_cells_equal():
    cells = json.loads(
        (
            ROOT
            / "research/aareco_its2027_scientific_validation/05_NEW_2x2_PROMPT_LOCK/cell_predictions_ids.json"
        ).read_text(encoding="utf-8")
    )
    a = cells["CONSTRAINED_EXTRACT_ONLY__LOCK_OFF_EVIDENCE_ON"]
    b = cells["CONSTRAINED_EXTRACT_ONLY__LOCK_ON_EVIDENCE_ON"]
    assert a == b


def test_e2_accepted_subset_of_stage1():
    s1 = {}
    for line in (
        ROOT
        / "research/aareco_e2_full432_confirmation_2026_11_06/raw/stage1/S1_HIERARCHY_SELECTION_FULL432.jsonl"
    ).read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            s1[r["fragment_id"]] = set(r.get("stage1_ids") or [])
    for line in (
        ROOT
        / "research/aareco_e2_full432_confirmation_2026_11_06/raw/stage2/E2_EXTRACT_ONLY_FULL432.jsonl"
    ).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        acc = set(r.get("accepted_ids") or [])
        assert acc <= s1[r["fragment_id"]]
