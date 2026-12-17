"""Production entrypoint for locked stage-two acceptance (fail-closed).

All Moodle-facing / API paths that convert raw model associations into
auto-accepted competency IDs must call ``process_locked_stage2`` rather than
``apply_policy`` with an unrestricted allowlist.

Official Moodle competency write-back is never performed here; callers must
keep write-back disabled unless a human review decision is recorded.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from moodle_competency.locked_stage2 import (
    LockedStageContractError,
    validate_locked_stage2,
)


# Explicit decision codes preserved in the audit ledger.
DECISION_CODES = (
    "INVALID_RESPONSE",
    "ID_NOT_SELECTED",
    "EVIDENCE_MISSING",
    "EVIDENCE_NONEXACT",
    "SOURCE_STALE",
    "PENDING_REVIEW",
    "AUTO_ACCEPT_EXACT",
)


def process_locked_stage2(
    *,
    raw_associations: Sequence[Mapping[str, Any]] | None,
    stage1_frozen_ids: Sequence[str] | None,
    candidate_ids: Sequence[str] | None,
    response_valid: bool | None,
    fragment_text: str,
    source_hash: str | None = None,
    policy: str = "V2_ANCHORED",
) -> dict[str, Any]:
    """Fail-closed production validation for locked two-stage alignment.

    Raises ``LockedStageContractError`` if required lock inputs are ``None``.
    Never returns auto-accepted IDs when ``response_valid is not True`` or when
    stage-one is empty. Never enables official Moodle write-back.
    """
    result = validate_locked_stage2(
        raw_associations=raw_associations,
        stage1_frozen_ids=stage1_frozen_ids,
        candidate_ids=candidate_ids,
        response_valid=response_valid,
        text=fragment_text,
        source_hash=source_hash,
        policy=policy,
        locked=True,
    )
    result["official_writeback"] = False
    result["auto_written_to_moodle"] = False
    if result.get("rejected_response"):
        result["ledger_code"] = "INVALID_RESPONSE"
    elif not result.get("auto_accepted_ids"):
        result["ledger_code"] = "PENDING_REVIEW"
    else:
        result["ledger_code"] = "AUTO_ACCEPT_EXACT"
    return result


def assert_no_unrestricted_allowlist(allowed: Sequence[str] | None) -> list[str]:
    """Convert allowlist inputs for production; None becomes deny-all []."""
    if allowed is None:
        return []
    return [str(x) for x in allowed]


__all__ = [
    "DECISION_CODES",
    "LockedStageContractError",
    "assert_no_unrestricted_allowlist",
    "process_locked_stage2",
]
