"""Property tests for deterministic stage-1 lock contract."""

from __future__ import annotations

import pytest

from moodle_competency.lock_contract import enforce_frozen_ids


def test_empty_stage1_rejects_all_candidate_intros():
    out = enforce_frozen_ids({"A", "B"}, set(), {"A", "B", "C"})
    assert out["accepted_ids"] == []
    assert out["introduced_rejected"] == ["A", "B"]
    assert out["dropped_by_stage2"] == []


def test_out_of_catalog_recorded_not_accepted():
    out = enforce_frozen_ids({"A", "Z"}, {"A"}, {"A", "B"})
    assert out["accepted_ids"] == ["A"]
    assert out["out_of_candidate"] == ["Z"]
    assert "Z" not in out["validated_ids"]


def test_lock_prevents_introduction_by_construction():
    out = enforce_frozen_ids({"A", "B"}, {"A"}, {"A", "B", "C"})
    assert out["accepted_ids"] == ["A"]
    assert out["introduced_rejected"] == ["B"]
    assert set(out["accepted_ids"]).isdisjoint(out["introduced_rejected"])


def test_drops_recorded():
    out = enforce_frozen_ids({"A"}, {"A", "B"}, {"A", "B"})
    assert out["accepted_ids"] == ["A"]
    assert out["dropped_by_stage2"] == ["B"]


def test_duplicate_raw_ids_normalized():
    out = enforce_frozen_ids(["A", "A", "B"], ["A"], ["A", "B"])
    assert out["accepted_ids"] == ["A"]
    assert out["introduced_rejected"] == ["B"]


def test_raw_and_validated_kept_distinct():
    out = enforce_frozen_ids({"A", "B", "Z"}, {"A"}, {"A", "B"})
    assert out["raw_model_ids"] == ["A", "B", "Z"]
    assert out["validated_ids"] == ["A"]


def test_stage1_subset_assert_when_complete_catalogue():
    with pytest.raises(AssertionError):
        # stage1 not subset of candidates → assert fires in complete-catalogue path
        enforce_frozen_ids(set(), {"X"}, {"A"})
