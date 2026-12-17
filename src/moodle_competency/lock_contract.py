"""Deterministic stage-1 ID lock validator (post-parse; never regenerates LLM output)."""

from __future__ import annotations

from typing import Iterable


def enforce_frozen_ids(
    raw_ids: set[str] | Iterable[str],
    stage1_ids: set[str] | Iterable[str],
    candidate_ids: set[str] | Iterable[str],
) -> dict[str, list[str]]:
    """Pure deterministic lock after parsing.

    accepted = candidate-valid IDs ∩ stage1
    Introductions and out-of-candidate IDs are recorded, never auto-accepted.
    """
    raw = {str(x) for x in raw_ids}
    stage1 = {str(x) for x in stage1_ids}
    candidates = {str(x) for x in candidate_ids}

    out_of_candidate = raw - candidates
    candidate_valid = raw & candidates
    introduced_after_s1 = candidate_valid - stage1
    accepted = candidate_valid & stage1
    dropped_by_stage2 = stage1 - candidate_valid

    assert accepted <= stage1 <= candidates

    return {
        "accepted_ids": sorted(accepted),
        "introduced_rejected": sorted(introduced_after_s1),
        "out_of_candidate": sorted(out_of_candidate),
        "dropped_by_stage2": sorted(dropped_by_stage2),
        "raw_model_ids": sorted(raw),
        "validated_ids": sorted(accepted),
    }
