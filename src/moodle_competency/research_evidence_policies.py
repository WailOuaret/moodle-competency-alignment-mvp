"""Research-only evidence policies for AARECO experiments.

These policies are NOT the frozen production validator. They operate on already
generated association objects and never invent quotations.

V2_ANCHORED adds literal source offsets, uniqueness checks, and candidate
allowlist enforcement. Semantic support remains UNKNOWN_UNTIL_REVIEW.

Software-guarantee rules for V2_ANCHORED (fail-closed):
- response_valid=False => whole-response rejection (no accepted IDs).
- allowed_candidates=[] (empty frozen S1) denies every ID; never treat empty as
  "no allowlist". Callers must not convert empty sets to None.
- allowed_candidates=None is fail-closed for V2_ANCHORED (treated as empty
  allowlist). Unrestricted scoring belongs in V3_SELECTION_ONLY_DIAGNOSTIC.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Sequence


def freeze_allowlist(ids: Sequence[str] | None) -> list[str]:
    """Build an allowlist without the empty→None fail-open anti-pattern.

    Empty input yields ``[]`` (deny-all under V2_ANCHORED), never ``None``.
    """
    return sorted({str(x) for x in (ids or []) if str(x)})


# Unicode whitespace categories used for whitespace-tolerant reconstruction.
# Intentionally excludes casefolding, accent stripping, stemming and
# punctuation normalization.
_WS_CHARS = {
    "\t",
    "\n",
    "\r",
    "\v",
    "\f",
    " ",
    "\u00a0",  # NBSP
    "\u1680",
    "\u2000",
    "\u2001",
    "\u2002",
    "\u2003",
    "\u2004",
    "\u2005",
    "\u2006",
    "\u2007",
    "\u2008",
    "\u2009",
    "\u200a",
    "\u2028",
    "\u2029",
    "\u202f",
    "\u205f",
    "\u3000",
}


def normalize_ws(text: str) -> str:
    """Collapse runs of Unicode whitespace to a single ASCII space and strip."""

    if not text:
        return ""
    out: list[str] = []
    prev_ws = False
    for ch in text:
        if ch in _WS_CHARS or (unicodedata.category(ch) == "Zs"):
            if not prev_ws:
                out.append(" ")
                prev_ws = True
        else:
            out.append(ch)
            prev_ws = False
    return "".join(out).strip()


def evidence_quotes(selection: Mapping[str, Any]) -> list[str]:
    evidence = selection.get("evidence")
    if evidence is None:
        return []
    if isinstance(evidence, str):
        return [evidence]
    if isinstance(evidence, list):
        out: list[str] = []
        for item in evidence:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, Mapping):
                out.append(str(item.get("quote") or item.get("text") or ""))
        return out
    return []


def quote_status(quote: str, fragment_text: str) -> str:
    """Legacy status helper used by V1/V2_SAFE_SPAN_REPAIR (no offsets)."""

    if not quote:
        return "missing"
    if quote in fragment_text:
        return "exact"
    if normalize_ws(quote) and normalize_ws(quote) in normalize_ws(fragment_text):
        return "safe_ws_repair"
    return "absent"


@dataclass(frozen=True)
class SourceSpan:
    status: str
    start: int | None = None
    end: int | None = None
    literal_slice: str | None = None
    match_count: int = 0
    provenance_flag: str | None = None
    semantic_support: str = "UNKNOWN_UNTIL_REVIEW"
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_whitespace_char(ch: str) -> bool:
    return ch in _WS_CHARS or unicodedata.category(ch) == "Zs"


def build_ws_norm_index(text: str) -> tuple[str, list[int]]:
    """Map normalized positions to original character indices.

    Returns (normalized_text_without_strip, orig_index_for_each_norm_char).
    Leading/trailing spaces are not stripped here so index math stays local;
    callers should strip query separately and search within the stripped form
    carefully. We strip both sides consistently via normalize_ws for matching.
    """

    norm_chars: list[str] = []
    orig_for_norm: list[int] = []
    prev_ws = False
    for i, ch in enumerate(text):
        if _is_whitespace_char(ch):
            if not prev_ws:
                norm_chars.append(" ")
                orig_for_norm.append(i)
                prev_ws = True
        else:
            norm_chars.append(ch)
            orig_for_norm.append(i)
            prev_ws = False
    # Strip leading/trailing single spaces from the normalized buffer while
    # keeping index alignment for interior content.
    start = 0
    end = len(norm_chars)
    while start < end and norm_chars[start] == " ":
        start += 1
    while end > start and norm_chars[end - 1] == " ":
        end -= 1
    return "".join(norm_chars[start:end]), orig_for_norm[start:end]


def _find_all_exact(haystack: str, needle: str) -> list[tuple[int, int]]:
    if not needle:
        return []
    out: list[tuple[int, int]] = []
    start = 0
    while True:
        idx = haystack.find(needle, start)
        if idx < 0:
            break
        out.append((idx, idx + len(needle)))
        start = idx + 1
    return out


def find_literal_source_spans(
    original_fragment: str,
    proposed_quote: str,
    *,
    allowed_candidates: Sequence[str] | None = None,
    selected_id: str | None = None,
    enforce_allowlist: bool = False,
) -> SourceSpan:
    """Locate a proposed quotation in the unmodified source fragment.

    Returns EXACT_VERIFIED or WHITESPACE_RECONSTRUCTED_EXACT only when a unique
    contiguous original slice can be recovered. Multiple matches yield
    AMBIGUOUS_PENDING_REVIEW (no silent auto-verify). Semantic support is never
    inferred here.

    When ``enforce_allowlist`` is True (V2_ANCHORED path), an empty allowlist
    rejects the selected id; ``None`` is also treated as empty (fail-closed).
    When ``enforce_allowlist`` is False, ``None`` means no allowlist check
    (legacy span helpers / unit tests without an id lock).
    """

    if selected_id is not None and (enforce_allowlist or allowed_candidates is not None):
        # Fail-closed: None under enforce_allowlist == empty deny-all set.
        allowed = {str(x) for x in (allowed_candidates or [])}
        if str(selected_id) not in allowed:
            return SourceSpan(
                status="INVALID_COMPETENCY_ID",
                detail=f"id {selected_id!r} not in allowlist",
            )

    if proposed_quote is None:
        return SourceSpan(status="MISSING_PENDING_REVIEW", detail="quote is None")
    if not isinstance(proposed_quote, str):
        return SourceSpan(status="BAD_SCHEMA", detail="quote is not a string")
    if proposed_quote == "":
        return SourceSpan(status="MISSING_PENDING_REVIEW", detail="empty quote")
    if proposed_quote.strip() == "":
        return SourceSpan(
            status="MISSING_PENDING_REVIEW",
            detail="whitespace-only quote",
        )

    # Reject zero-width / non-contiguous acceptance: only contiguous substrings.
    # Zero-width characters inside the quote are allowed only if present in source.
    exact_hits = _find_all_exact(original_fragment, proposed_quote)
    if len(exact_hits) == 1:
        start, end = exact_hits[0]
        literal = original_fragment[start:end]
        if literal != proposed_quote:
            return SourceSpan(
                status="BAD_SCHEMA",
                detail="exact slice mismatch after find",
            )
        return SourceSpan(
            status="EXACT_VERIFIED",
            start=start,
            end=end,
            literal_slice=literal,
            match_count=1,
            provenance_flag="exact_unique",
        )
    if len(exact_hits) > 1:
        start, end = exact_hits[0]
        return SourceSpan(
            status="AMBIGUOUS_PENDING_REVIEW",
            start=start,
            end=end,
            literal_slice=original_fragment[start:end],
            match_count=len(exact_hits),
            provenance_flag="exact_ambiguous_first_shown",
            detail=f"{len(exact_hits)} exact occurrences",
        )

    # Whitespace-tolerant path: map normalized match back to original indices.
    norm_frag, orig_idx = build_ws_norm_index(original_fragment)
    norm_quote = normalize_ws(proposed_quote)
    if not norm_quote:
        return SourceSpan(status="MISSING_PENDING_REVIEW", detail="normalized quote empty")

    ws_hits: list[tuple[int, int]] = []
    search_from = 0
    while True:
        idx = norm_frag.find(norm_quote, search_from)
        if idx < 0:
            break
        # Map normalized [idx, idx+len) to original [start, end)
        # orig_idx[j] is the original index of the j-th normalized char.
        # End is exclusive: one past the last matched char.
        first_orig = orig_idx[idx]
        last_norm = idx + len(norm_quote) - 1
        last_orig = orig_idx[last_norm]
        # Extend end to include any trailing whitespace chars that were collapsed
        # after the last matched non-ws? Spec: return contiguous original slice
        # covering the matched characters. Use last_orig+1 as exclusive end of
        # the last matched original character.
        end_orig = last_orig + 1
        literal = original_fragment[first_orig:end_orig]
        # Verify that normalizing the literal recovers the normalized quote.
        if normalize_ws(literal) != norm_quote:
            search_from = idx + 1
            continue
        ws_hits.append((first_orig, end_orig))
        search_from = idx + 1

    if len(ws_hits) == 1:
        start, end = ws_hits[0]
        literal = original_fragment[start:end]
        return SourceSpan(
            status="WHITESPACE_RECONSTRUCTED_EXACT",
            start=start,
            end=end,
            literal_slice=literal,
            match_count=1,
            provenance_flag="ws_unique",
        )
    if len(ws_hits) > 1:
        start, end = ws_hits[0]
        return SourceSpan(
            status="AMBIGUOUS_PENDING_REVIEW",
            start=start,
            end=end,
            literal_slice=original_fragment[start:end],
            match_count=len(ws_hits),
            provenance_flag="ws_ambiguous_first_shown",
            detail=f"{len(ws_hits)} whitespace-tolerant occurrences",
        )

    return SourceSpan(
        status="MISSING_PENDING_REVIEW",
        detail="no contiguous source match",
    )


@dataclass
class AssociationDecision:
    competency_id: str | None
    accepted: bool
    status: str
    span: SourceSpan | None = None
    pending_teacher: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "competency_id": self.competency_id,
            "accepted": self.accepted,
            "status": self.status,
            "pending_teacher": self.pending_teacher,
            "span": self.span.to_dict() if self.span else None,
            "notes": list(self.notes),
        }


def apply_policy(
    *,
    selected: Sequence[Mapping[str, Any]] | None,
    fragment_text: str,
    policy: str,
    response_valid: bool | None = True,
    allowed_candidates: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Return accepted IDs under a named research policy."""

    selected = list(selected or [])
    if policy == "V0_FROZEN":
        if response_valid is False:
            return {
                "accepted_ids": [],
                "pending_teacher_ids": [],
                "rejected_response": True,
                "decisions": [],
            }
        ids = []
        for item in selected:
            cid = item.get("idnumber") or item.get("competency_id")
            if cid:
                ids.append(str(cid))
        return {
            "accepted_ids": ids,
            "pending_teacher_ids": [],
            "rejected_response": False,
            "decisions": [],
        }

    if policy == "V3_SELECTION_ONLY_DIAGNOSTIC":
        ids = []
        for item in selected:
            cid = item.get("idnumber") or item.get("competency_id")
            if cid:
                ids.append(str(cid))
        return {
            "accepted_ids": ids,
            "pending_teacher_ids": [],
            "rejected_response": False,
            "diagnostic_only": True,
            "decisions": [],
        }

    # Problem A fix: V2_ANCHORED must whole-response-reject invalid model responses.
    # A valid quote must not salvage associations from an invalid response envelope.
    if policy == "V2_ANCHORED" and response_valid is False:
        return {
            "accepted_ids": [],
            "pending_teacher_ids": [],
            "rejected_response": True,
            "decisions": [],
            "notes": ["whole-response rejection: response_valid=False"],
        }

    # Problem B fix: for V2_ANCHORED, None allowlist is fail-closed (deny-all),
    # never unrestricted. Empty frozen S1 => accept nothing.
    v2_allowlist: list[str] | None = None
    if policy == "V2_ANCHORED":
        v2_allowlist = freeze_allowlist(allowed_candidates)

    accepted: list[str] = []
    pending: list[str] = []
    decisions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for item in selected:
        cid_raw = item.get("idnumber") or item.get("competency_id")
        if not cid_raw:
            decisions.append(
                AssociationDecision(
                    competency_id=None,
                    accepted=False,
                    status="BAD_SCHEMA",
                    notes=["missing competency id"],
                ).to_dict()
            )
            continue
        cid = str(cid_raw)

        if policy == "V2_ANCHORED":
            if cid in seen_ids:
                decisions.append(
                    AssociationDecision(
                        competency_id=cid,
                        accepted=False,
                        status="BAD_SCHEMA",
                        notes=["duplicate competency id in selection"],
                    ).to_dict()
                )
                continue
            seen_ids.add(cid)

            assert v2_allowlist is not None
            allowed = set(v2_allowlist)
            if cid not in allowed:
                decisions.append(
                    AssociationDecision(
                        competency_id=cid,
                        accepted=False,
                        status="INVALID_COMPETENCY_ID",
                        span=SourceSpan(
                            status="INVALID_COMPETENCY_ID",
                            detail="not in Top-K / frozen-S1 allowlist (fail-closed)",
                        ),
                        notes=[
                            "rejected: not in allowed_candidates",
                            "empty_or_missing_allowlist_is_deny_all"
                            if not allowed
                            else "rejected: id outside allowlist",
                        ],
                    ).to_dict()
                )
                continue

            quotes = evidence_quotes(item)
            if not quotes:
                span = SourceSpan(status="MISSING_PENDING_REVIEW", detail="no evidence quotes")
                decisions.append(
                    AssociationDecision(
                        competency_id=cid,
                        accepted=False,
                        status=span.status,
                        span=span,
                        pending_teacher=True,
                    ).to_dict()
                )
                pending.append(cid)
                continue

            # Accept if ANY quote yields a unique verified span.
            best: SourceSpan | None = None
            for q in quotes:
                span = find_literal_source_spans(
                    fragment_text,
                    q,
                    allowed_candidates=v2_allowlist,
                    selected_id=cid,
                    enforce_allowlist=True,
                )
                if span.status in (
                    "EXACT_VERIFIED",
                    "WHITESPACE_RECONSTRUCTED_EXACT",
                ):
                    best = span
                    break
                if best is None:
                    best = span
                elif span.status == "AMBIGUOUS_PENDING_REVIEW" and best.status not in (
                    "EXACT_VERIFIED",
                    "WHITESPACE_RECONSTRUCTED_EXACT",
                ):
                    best = span

            assert best is not None
            if best.status in ("EXACT_VERIFIED", "WHITESPACE_RECONSTRUCTED_EXACT"):
                # Final integrity: accepted literal must be contiguous substring.
                lit = best.literal_slice or ""
                if best.start is None or best.end is None:
                    decisions.append(
                        AssociationDecision(
                            competency_id=cid,
                            accepted=False,
                            status="BAD_SCHEMA",
                            span=best,
                            notes=["missing offsets"],
                        ).to_dict()
                    )
                    continue
                if fragment_text[best.start : best.end] != lit:
                    decisions.append(
                        AssociationDecision(
                            competency_id=cid,
                            accepted=False,
                            status="BAD_SCHEMA",
                            span=best,
                            notes=["offset slice mismatch"],
                        ).to_dict()
                    )
                    continue
                if lit not in fragment_text:
                    decisions.append(
                        AssociationDecision(
                            competency_id=cid,
                            accepted=False,
                            status="BAD_SCHEMA",
                            span=best,
                            notes=["literal not contiguous substring"],
                        ).to_dict()
                    )
                    continue
                accepted.append(cid)
                decisions.append(
                    AssociationDecision(
                        competency_id=cid,
                        accepted=True,
                        status=best.status,
                        span=best,
                    ).to_dict()
                )
            elif best.status == "AMBIGUOUS_PENDING_REVIEW":
                pending.append(cid)
                decisions.append(
                    AssociationDecision(
                        competency_id=cid,
                        accepted=False,
                        status=best.status,
                        span=best,
                        pending_teacher=True,
                    ).to_dict()
                )
            else:
                pending.append(cid)
                decisions.append(
                    AssociationDecision(
                        competency_id=cid,
                        accepted=False,
                        status=best.status,
                        span=best,
                        pending_teacher=True,
                    ).to_dict()
                )
            continue

        # Legacy policies (V1 / V2_SAFE_SPAN_REPAIR / V4)
        statuses = [quote_status(q, fragment_text) for q in evidence_quotes(item)] or [
            "missing"
        ]
        ok_exact = "exact" in statuses
        ok_repair = "safe_ws_repair" in statuses
        if policy == "V1_PER_ASSOC":
            if ok_exact:
                accepted.append(cid)
        elif policy == "V2_SAFE_SPAN_REPAIR":
            if ok_exact or ok_repair:
                accepted.append(cid)
        elif policy == "V4_SPLIT_STATUS":
            if ok_exact or ok_repair:
                accepted.append(cid)
            else:
                pending.append(cid)
        else:
            raise ValueError(f"Unknown policy: {policy}")

    return {
        "accepted_ids": accepted,
        "pending_teacher_ids": pending,
        "rejected_response": False,
        "decisions": decisions,
    }
