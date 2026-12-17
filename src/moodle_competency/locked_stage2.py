"""Typed locked stage-two validation contract (fail-closed).

Separates candidate_ids (Top-K) from stage1_frozen_ids (the lock).
Production locked processing never treats None as unbounded.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from moodle_competency.research_evidence_policies import apply_policy, evidence_quotes


class LockedStageContractError(ValueError):
    """Raised when locked mode receives None for required ID sets."""


def validate_locked_stage2(
    *,
    raw_associations: Sequence[Mapping[str, Any]] | None,
    stage1_frozen_ids: Sequence[str] | None,
    candidate_ids: Sequence[str] | None,
    response_valid: bool | None,
    text: str,
    source_hash: str | None = None,
    policy: str = "V2_ANCHORED",
    locked: bool = True,
) -> dict[str, Any]:
    """Validate stage-two associations under an explicit lock contract.

    Decision (documented): invalid response => whole-response rejection
    (no auto-accepted IDs; pending = sorted stage1 for review ledger).

    When ``locked=True``:
    - ``stage1_frozen_ids is None`` or ``candidate_ids is None`` => raise
    - empty stage1 => accept nothing (fail-closed)
    - auto_accepted ⊆ stage1 ⊆ candidates
    """
    if locked:
        if stage1_frozen_ids is None or candidate_ids is None:
            raise LockedStageContractError(
                "locked stage requires explicit stage1_frozen_ids and candidate_ids "
                "(None is not allowed; use empty set to deny all)"
            )
        s1 = {str(x) for x in stage1_frozen_ids}
        cand = {str(x) for x in candidate_ids}
        if not s1 <= cand:
            raise LockedStageContractError("stage1 must be subset of candidate set")
    else:
        # Legacy/unbounded research mode — not production locked processing.
        s1 = {str(x) for x in (stage1_frozen_ids or [])}
        cand = {str(x) for x in (candidate_ids or [])}

    if response_valid is not True:
        return {
            "auto_accepted_ids": [],
            "pending_ids": sorted(s1),
            "rejected_response": True,
            "reason": "INVALID_RESPONSE",
            "introduced_ids": [],
            "out_of_candidate_ids": [],
            "decisions": [],
            "source_hash": source_hash,
            "policy": policy,
        }

    # Parse associations; only IDs in S1 may be auto-accepted.
    selected = list(raw_associations or [])
    raw_ids: list[str] = []
    for item in selected:
        cid = item.get("idnumber") or item.get("competency_id")
        if cid:
            raw_ids.append(str(cid))

    introduced = sorted({c for c in raw_ids if c in cand and c not in s1})
    out_of_cand = sorted({c for c in raw_ids if c not in cand})

    # Restrict policy scoring to stage1 allowlist (deny introductions).
    # Filter selected down to S1 members for auto-accept path; introductions logged.
    s1_selected = []
    for item in selected:
        cid = item.get("idnumber") or item.get("competency_id")
        if cid and str(cid) in s1:
            s1_selected.append(item)

    res = apply_policy(
        selected=s1_selected,
        fragment_text=text,
        policy=policy,
        response_valid=True,
        allowed_candidates=sorted(s1),
    )
    auto = [str(x) for x in (res.get("accepted_ids") or [])]
    pending = [str(x) for x in (res.get("pending_teacher_ids") or [])]

    # Any S1 id not auto-accepted becomes pending if not already listed.
    for cid in sorted(s1):
        if cid not in auto and cid not in pending:
            # missing from model output or failed evidence
            if cid not in raw_ids:
                pending.append(cid)

    auto_set = set(auto)
    assert auto_set <= s1 <= cand

    return {
        "auto_accepted_ids": sorted(auto_set),
        "pending_ids": sorted(set(pending)),
        "rejected_response": False,
        "reason": "OK",
        "introduced_ids": introduced,
        "out_of_candidate_ids": out_of_cand,
        "decisions": res.get("decisions") or [],
        "source_hash": source_hash,
        "policy": policy,
        "raw_model_ids": sorted(set(raw_ids)),
    }
