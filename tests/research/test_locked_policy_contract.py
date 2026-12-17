"""Hard-gate regressions for locked stage-two fail-open defects A/B."""

from __future__ import annotations

import pytest

from moodle_competency.locked_stage2 import (
    LockedStageContractError,
    validate_locked_stage2,
)
from moodle_competency.research_evidence_policies import apply_policy


def test_A_response_invalid_exact_quote_no_accept():
    out = apply_policy(
        selected=[{"idnumber": "C1", "evidence": ["alpha beta"]}],
        fragment_text="alpha beta",
        policy="V2_ANCHORED",
        response_valid=False,
        allowed_candidates=["C1"],
    )
    assert out["accepted_ids"] == []
    assert out["rejected_response"] is True


def test_A_locked_contract_invalid_response():
    out = validate_locked_stage2(
        raw_associations=[{"idnumber": "C1", "evidence": ["alpha beta"]}],
        stage1_frozen_ids=["C1"],
        candidate_ids=["C1"],
        response_valid=False,
        text="alpha beta",
    )
    assert out["auto_accepted_ids"] == []
    assert out["rejected_response"] is True
    assert out["reason"] == "INVALID_RESPONSE"
    assert out["pending_ids"] == ["C1"]


def test_B_empty_s1_exact_quote_no_accept():
    out = apply_policy(
        selected=[{"idnumber": "C1", "evidence": ["alpha beta"]}],
        fragment_text="alpha beta",
        policy="V2_ANCHORED",
        response_valid=True,
        allowed_candidates=[],
    )
    assert out["accepted_ids"] == []


def test_B_locked_empty_s1_introduces_logged():
    out = validate_locked_stage2(
        raw_associations=[{"idnumber": "C1", "evidence": ["alpha beta"]}],
        stage1_frozen_ids=[],
        candidate_ids=["C1", "C2"],
        response_valid=True,
        text="alpha beta",
    )
    assert out["auto_accepted_ids"] == []
    assert "C1" in out["introduced_ids"]


def test_B_none_s1_raises_in_locked_mode():
    with pytest.raises(LockedStageContractError):
        validate_locked_stage2(
            raw_associations=[{"idnumber": "C1", "evidence": ["alpha beta"]}],
            stage1_frozen_ids=None,
            candidate_ids=["C1"],
            response_valid=True,
            text="alpha beta",
            locked=True,
        )


def test_B_none_candidates_raises_in_locked_mode():
    with pytest.raises(LockedStageContractError):
        validate_locked_stage2(
            raw_associations=[],
            stage1_frozen_ids=[],
            candidate_ids=None,
            response_valid=True,
            text="x",
            locked=True,
        )


def test_stage2_id_outside_s1_rejected_even_with_exact_quote():
    out = validate_locked_stage2(
        raw_associations=[{"idnumber": "C2", "evidence": ["alpha beta"]}],
        stage1_frozen_ids=["C1"],
        candidate_ids=["C1", "C2"],
        response_valid=True,
        text="alpha beta",
    )
    assert out["auto_accepted_ids"] == []
    assert "C2" in out["introduced_ids"]


def test_happy_path_s1_exact_quote_accepted():
    out = validate_locked_stage2(
        raw_associations=[{"idnumber": "C1", "evidence": ["alpha beta"]}],
        stage1_frozen_ids=["C1"],
        candidate_ids=["C1", "C2"],
        response_valid=True,
        text="alpha beta",
    )
    assert out["auto_accepted_ids"] == ["C1"]
    assert out["rejected_response"] is False


def test_out_of_catalogue_rejected():
    out = validate_locked_stage2(
        raw_associations=[{"idnumber": "CX", "evidence": ["alpha beta"]}],
        stage1_frozen_ids=["C1"],
        candidate_ids=["C1", "C2"],
        response_valid=True,
        text="alpha beta",
    )
    assert out["auto_accepted_ids"] == []
    assert "CX" in out["out_of_candidate_ids"]


def test_stage1_must_subset_candidates():
    with pytest.raises(LockedStageContractError):
        validate_locked_stage2(
            raw_associations=[],
            stage1_frozen_ids=["C9"],
            candidate_ids=["C1"],
            response_valid=True,
            text="x",
        )


def test_invariant_accepted_subseteq_s1_subseteq_cand():
    out = validate_locked_stage2(
        raw_associations=[
            {"idnumber": "C1", "evidence": ["alpha"]},
            {"idnumber": "C2", "evidence": ["alpha"]},
        ],
        stage1_frozen_ids=["C1"],
        candidate_ids=["C1", "C2", "C3"],
        response_valid=True,
        text="alpha",
    )
    s1 = {"C1"}
    cand = {"C1", "C2", "C3"}
    auto = set(out["auto_accepted_ids"])
    assert auto <= s1 <= cand


def test_production_entrypoint_never_writeback():
    from moodle_competency.production_stage2 import process_locked_stage2

    out = process_locked_stage2(
        raw_associations=[{"idnumber": "C1", "evidence": ["alpha beta"]}],
        stage1_frozen_ids=["C1"],
        candidate_ids=["C1"],
        response_valid=True,
        fragment_text="alpha beta",
    )
    assert out["official_writeback"] is False
    assert out["auto_written_to_moodle"] is False
    assert out["auto_accepted_ids"] == ["C1"]
    assert out["ledger_code"] == "AUTO_ACCEPT_EXACT"


def test_production_invalid_response_queued_not_accepted():
    from moodle_competency.production_stage2 import process_locked_stage2

    out = process_locked_stage2(
        raw_associations=[{"idnumber": "C1", "evidence": ["alpha beta"]}],
        stage1_frozen_ids=["C1"],
        candidate_ids=["C1"],
        response_valid=False,
        fragment_text="alpha beta",
    )
    assert out["auto_accepted_ids"] == []
    assert out["ledger_code"] == "INVALID_RESPONSE"
    assert out["official_writeback"] is False


def test_production_none_allowlist_raises():
    from moodle_competency.production_stage2 import (
        LockedStageContractError,
        process_locked_stage2,
    )

    with pytest.raises(LockedStageContractError):
        process_locked_stage2(
            raw_associations=[],
            stage1_frozen_ids=None,
            candidate_ids=["C1"],
            response_valid=True,
            fragment_text="x",
        )
