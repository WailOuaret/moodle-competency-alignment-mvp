"""Historical 08e12eb policy helpers: strict JSON decoding, anchoring, and graph rule.

Mirrors the exact historical scoring/validation logic in commit `08e12eb`
(`final_architecture/common_policy.py`) used by UTC417 Joint (`J_Q_1024`),
Two-Stage (`T_Q_512_512`), and UTC417 Evidence Recovery:
  1. `decode_llm_response`: rejects transport failure, `done_reason == "length"`
     (`TRUNCATED`), duplicate JSON keys (`PARSE_FAIL`), and non-dict (`BAD_SCHEMA`).
  2. `parse_selected_ids`: validates `list[str]` and splits permitted vs unauthorized IDs.
  3. `parse_evidence_rows`: validates `list[dict]`, rejects duplicate competency rows.
  4. `anchor_quotes_strict`: verifies literal or whitespace-reconstructed exact spans
     via `moodle_competency.research_evidence_policies.find_literal_source_spans`.
  5. `d2_prefer_child`: removal-only ontology graph rule dropping a parent competency
     when any direct child is also accepted (`final <= pre_graph <= selected <= candidates`).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from moodle_competency.research_evidence_policies import find_literal_source_spans  # noqa: E402


def strict_json_loads(content: str) -> Any:
    """Parse JSON while rejecting duplicate object keys and NaN/Infinity constants."""

    def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(f"DUPLICATE_JSON_KEY: {k}")
            out[k] = v
        return out

    def _reject_nonfinite(token: str) -> Any:
        raise ValueError(f"NONFINITE_JSON_CONSTANT: {token}")

    return json.loads(content, object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_nonfinite)


def decode_llm_response(
    *,
    content: str,
    transport_status: str,
    done_reason: str | None,
) -> tuple[dict[str, Any] | None, str]:
    """Decode raw model response following the exact 08e12eb status taxonomy."""
    if transport_status != "OK":
        return None, "TRANSPORT_FAILURE"
    if done_reason == "length":
        return None, "TRUNCATED"
    if not content.strip():
        return None, "PARSE_FAIL"
    try:
        obj = strict_json_loads(content)
    except Exception:
        return None, "PARSE_FAIL"
    if not isinstance(obj, dict):
        return None, "BAD_SCHEMA"
    return obj, "VALID"


def parse_selected_ids(
    obj: dict[str, Any],
    permitted: set[str],
) -> tuple[list[str], list[str], str]:
    """Extract deduplicated `selected_ids` split into permitted vs unauthorized IDs."""
    ids = obj.get("selected_ids")
    if not isinstance(ids, list) or any(not isinstance(x, str) for x in ids):
        return [], [], "BAD_SCHEMA"
    seen: set[str] = set()
    selected: list[str] = []
    unauthorized: list[str] = []
    for cid in ids:
        if cid in seen:
            continue
        seen.add(cid)
        if cid in permitted:
            selected.append(cid)
        else:
            unauthorized.append(cid)
    return selected, unauthorized, "VALID"


def parse_evidence_rows(obj: dict[str, Any]) -> tuple[dict[str, list[str]] | None, str]:
    """Parse `evidence: [{id, quotes}]`, rejecting malformed or duplicate rows."""
    ev = obj.get("evidence")
    if not isinstance(ev, list):
        return None, "BAD_SCHEMA"
    rows: dict[str, list[str]] = {}
    for row in ev:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            return None, "BAD_SCHEMA"
        cid = row["id"]
        quotes = row.get("quotes")
        if quotes is None:
            quotes = []
        if not isinstance(quotes, list) or any(not isinstance(q, str) for q in quotes):
            return None, "BAD_SCHEMA"
        if cid in rows:
            return None, "DUPLICATE_COMPETENCY_ROW"
        rows[cid] = quotes
    return rows, "VALID"


def anchor_quotes_strict(
    text: str,
    quotes: list[str],
    allowed_ids: set[str],
    cid: str,
) -> tuple[list[dict[str, Any]], str]:
    """Anchor quotes using the exact literal / whitespace-reconstructed span matcher."""
    if not quotes:
        return [], "EMPTY_EVIDENCE"
    anchors: list[dict[str, Any]] = []
    reasons: list[str] = []
    for q in quotes:
        span = find_literal_source_spans(
            text,
            q,
            allowed_candidates=allowed_ids,
            selected_id=cid,
            enforce_allowlist=True,
        )
        if span.status in {"EXACT_VERIFIED", "WHITESPACE_RECONSTRUCTED_EXACT"}:
            anchors.append(
                {
                    "quote": q,
                    "start": span.start,
                    "end": span.end,
                    "status": span.status,
                    "literal": span.literal_slice,
                }
            )
        else:
            reasons.append(span.status)
    if anchors:
        return anchors, "ANCHORED"
    return [], reasons[0] if reasons else "UNANCHORABLE"


def d2_prefer_child(accepted_ids: set[str], ontology: dict[str, Any]) -> set[str]:
    """Removal-only ontology graph rule: drop parent if any accepted direct child is present."""
    children_of: dict[str, set[str]] = {}
    for cid, meta in ontology.items():
        kids = (meta.get("neighbors") or {}).get("children") or []
        for ch in kids:
            children_of.setdefault(cid, set()).add(ch)
    out = set(accepted_ids)
    for parent, kids in children_of.items():
        if parent in out and (kids & out):
            out.discard(parent)
    assert out <= accepted_ids
    return out


def evaluate_common_policy(
    item: dict[str, Any],
    selected: list[str],
    evidence_by_id: dict[str, list[str]],
    ontology: dict[str, Any],
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], list[str], list[str]]:
    """Run exact 08e12eb anchoring + `d2_prefer_child` graph rule.

    Returns `(final_anchors_by_id, ledger_rows, pre_graph_ids, final_accepted_ids)`.
    """
    permitted = set(item["ordered_candidate_ids"])
    frozen = frozenset(selected)
    assert frozen <= permitted
    accepted_pre: dict[str, list[dict[str, Any]]] = {}
    ledger: list[dict[str, Any]] = []
    for cid in sorted(frozen):
        quotes = evidence_by_id.get(cid)
        if quotes is None:
            ledger.append({"id": cid, "pre_accept": False, "reason": "MISSING_EVIDENCE_ROW"})
            continue
        anchors, reason = anchor_quotes_strict(item["text"], quotes, permitted, cid)
        if anchors:
            accepted_pre[cid] = anchors
            ledger.append({"id": cid, "pre_accept": True, "reason": reason})
        else:
            ledger.append({"id": cid, "pre_accept": False, "reason": reason})
    for cid in sorted(set(evidence_by_id) - frozen):
        ledger.append({"id": cid, "pre_accept": False, "reason": "OUTSIDE_FROZEN_SELECTION"})
    pre_graph_ids = sorted(accepted_pre)
    final_ids = sorted(d2_prefer_child(set(accepted_pre), ontology))
    assert set(final_ids) <= set(pre_graph_ids) <= frozen <= permitted
    final_anchors = {cid: accepted_pre[cid] for cid in final_ids}
    return final_anchors, ledger, pre_graph_ids, final_ids
