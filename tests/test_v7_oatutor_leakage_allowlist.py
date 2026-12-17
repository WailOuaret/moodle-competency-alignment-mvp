"""V7: OATutor model-visible schema allowlist (no gold leakage)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
V6B = ROOT / "research/independent_validation/campaign_v6/04_datasets/oatutor_v6b"
ALLOWED = {"fragment_id", "course_id", "text", "source_record_id", "text_sha256"}
FORBIDDEN = {"gold_competency_ids", "publisher_skill_tags", "gold", "label", "labels", "y_true", "human_gold"}

pytestmark = pytest.mark.skipif(
    not (V6B / "EVAL_RECORDS.jsonl").exists(),
    reason="Local campaign_v6 research data not present in clean checkout",
)


def test_v6b_eval_records_allowlist():
    path = V6B / "EVAL_RECORDS.jsonl"
    assert path.exists(), "V6B EVAL_RECORDS missing"
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        assert set(row) <= ALLOWED, sorted(set(row) - ALLOWED)
        for f in FORBIDDEN:
            assert f not in row
        assert (row.get("text") or "").strip()


def test_v6b_catalog_ids_valid_syntax():
    ids = json.loads((V6B / "FAIR_CATALOG_IDS.json").read_text(encoding="utf-8"))
    assert len(ids) >= 900
    for s in ids:
        assert isinstance(s, str) and s.strip() and s == s.strip()
        assert not s.lower().startswith("http")
        assert not s.endswith("(")
