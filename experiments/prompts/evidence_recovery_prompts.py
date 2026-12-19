"""Exact historical prompts and response normalizer for UTC417 & P6 Evidence Recovery.

Preserved verbatim from:
  - research/aareco_evidence_stage_repair_2026_11_06/code/evidence_prompts.py
  - research/aareco_supervisor_selection_2026_11_06/code/common.py
Used in P6 fixed-authorization regeneration (20261213T012003Z).
"""

from __future__ import annotations

import json
from typing import Any

SPECIFICITY_RULE = (
    "SPECIFICITY: Classify each allowed candidate conceptually as DIRECT MATCH (resource teaches/explains/"
    "requires/assesses that skill), TOO BROAD (encompasses the topic but less specific than warranted), "
    "TOO NARROW (requires details not evidenced), MERELY RELATED (same discipline/nearby concept without "
    "direct teaching/assessment evidence), or NO MATCH. Select only DIRECT MATCH competencies at the most "
    "appropriate specificity level. True abstention is allowed (empty selected / abstain=true). "
    "Multiple labels remain legal only if each has distinct direct support. Do not reflexively delete every "
    "parent, and do not force exactly one label. Prefer a specific child over a broad parent when the "
    "fragment directly supports the child; keep a parent only when the fragment supports the parent "
    "directly and no more specific candidate is directly supported."
)

HIERARCHY_RULE = (
    "HIERARCHY: Prefer a specific child competency that the fragment DIRECTLY teaches/assesses over a broad "
    "parent umbrella. Do not output a broad parent merely because the topic is related. "
    "Do not infer a child solely from a parent label."
)


def build_one_pass_prompt(
    *,
    fragment_id: str,
    fragment_text: str,
    title: str,
    candidates: list[dict[str, Any]],
    instruction_mode: str = "hierarchy",
    two_stage_selection_only: bool = False,
) -> str:
    """Preserved P6 / Nov-6 joint & Stage-1 prompt builder."""
    lines = []
    for c in candidates:
        block = [
            f"Candidate {c['rank']}: {c['idnumber']}",
            f"Name: {c.get('shortname') or ''}",
            f"Description: {c.get('description_text') or ''}",
            "Retrieval score: [MASKED]",
        ]
        lines.append("\n".join(block))
    allowed = [str(c["idnumber"]) for c in candidates]
    if two_stage_selection_only:
        example = {
            "fragment_id": fragment_id,
            "selected": [{"idnumber": "EXAMPLE_COMPETENCY_ID", "reason": "Formatting example only.", "confidence": 0.5}],
            "abstain": False,
            "overall_reason": "Formatting example only.",
        }
        rules = [
            "You align a Moodle learning-resource fragment to UTC competencies.",
            f"Select only from allowed IDs: {', '.join(allowed)}.",
            "Never invent IDs. Select 0–3 competencies. Prefer abstention over weak matches.",
            "STAGE 1 SELECTION ONLY: return selected IDs and reasons. Do NOT produce evidence quotes or character offsets in this stage.",
            "EXAMPLE_COMPETENCY_ID is NOT a real candidate — never select it.",
            "Return JSON only.",
        ]
    else:
        example = {
            "fragment_id": fragment_id,
            "selected": [
                {
                    "idnumber": "EXAMPLE_COMPETENCY_ID",
                    "evidence": ["Exact quote from the fragment"],
                    "reason": "Formatting example only — not a recommendation.",
                    "confidence": 0.5,
                }
            ],
            "abstain": False,
            "overall_reason": "Formatting example only.",
        }
        rules = [
            "You align a Moodle learning-resource fragment to UTC competencies.",
            f"Select only from allowed IDs: {', '.join(allowed)}.",
            "Never invent IDs. Select 0–3 competencies. Prefer abstention over weak matches.",
            "Every selected ID needs at least one evidence quote that is an exact contiguous substring of FRAGMENT_TEXT.",
            "Do not paraphrase. Do not use candidate descriptions as evidence.",
            "EXAMPLE_COMPETENCY_ID is NOT a real candidate — never select it.",
            "Return JSON only.",
        ]
    if instruction_mode in {"hierarchy", "both"}:
        rules.append(HIERARCHY_RULE)
    if instruction_mode in {"specificity", "both"}:
        rules.append(SPECIFICITY_RULE)
    return (
        f"{chr(10).join(f'{i + 1}. {r}' for i, r in enumerate(rules))}\n\n"
        f"FRAGMENT_ID: {fragment_id}\n"
        f"TITLE: {title}\n\n"
        f"FRAGMENT_TEXT:\n{fragment_text}\n\n"
        f"CANDIDATES:\n{chr(10).join(lines)}\n\n"
        f"EXAMPLE JSON FORMAT (not a recommendation):\n"
        f"{json.dumps(example, ensure_ascii=False, indent=2)}\n"
    )


def build_e0_evidence_prompt(
    *,
    fragment_id: str,
    fragment_text: str,
    title: str,
    selected_ids: list[str],
    meta_by_id: dict[str, dict[str, Any]],
) -> str:
    """Legacy evidence prompt (invites omitting IDs when no exact quote exists)."""
    blocks = []
    for cid in selected_ids:
        m = meta_by_id[cid]
        blocks.append(
            f"- {cid}: {m.get('shortname') or m.get('label') or ''}\n"
            f"  Description: {(m.get('description_text') or m.get('description') or '')[:400]}"
        )
    example = {
        "fragment_id": fragment_id,
        "selected": [
            {
                "idnumber": selected_ids[0] if selected_ids else "EXAMPLE_COMPETENCY_ID",
                "evidence": ["Exact contiguous quote from FRAGMENT_TEXT"],
                "char_start": 0,
                "char_end": 10,
                "reason": "Formatting example only.",
                "confidence": 0.5,
            }
        ],
        "abstain": False,
        "overall_reason": "Formatting example only.",
    }
    return (
        f"1. Extract evidence for already-selected competency IDs only.\n"
        f"2. Allowed IDs: {', '.join(selected_ids) if selected_ids else '(none)'}.\n"
        f"3. For each ID, return the smallest original contiguous FRAGMENT_TEXT substring that supports it, plus [start,end) character offsets if possible.\n"
        f"4. Do not invent quotes. Do not add new competency IDs. If no exact quote exists, omit that ID.\n"
        f"5. Return JSON only.\n\n"
        f"FRAGMENT_ID: {fragment_id}\n"
        f"TITLE: {title}\n\n"
        f"FRAGMENT_TEXT:\n{fragment_text}\n\n"
        f"SELECTED_COMPETENCIES:\n{chr(10).join(blocks) if blocks else '(none — return empty selected)'}\n\n"
        f"EXAMPLE JSON FORMAT (not a recommendation):\n{json.dumps(example, ensure_ascii=False, indent=2)}\n"
    )


def build_e2_extract_only_prompt(
    *,
    fragment_id: str,
    fragment_text: str,
    title: str,
    selected_ids: list[str],
    meta_by_id: dict[str, dict[str, Any]],
) -> str:
    """Extract-only prompt: fixed authorization, neutral placeholder, per-ID FOUND_EXACT/NOT_FOUND."""
    blocks = []
    for cid in selected_ids:
        m = meta_by_id[cid]
        blocks.append(
            f"- {cid}: {m.get('shortname') or m.get('label') or ''}\n"
            f"  Description: {(m.get('description_text') or m.get('description') or '')[:400]}"
        )
    example = {
        "fragment_id": fragment_id,
        "selected": [
            {
                "idnumber": "PLACEHOLDER_ID_NOT_REAL",
                "evidence": ["PLACEHOLDER_EXACT_QUOTE_FROM_FRAGMENT_ONLY"],
                "status": "FOUND_EXACT",
                "reason": "Formatting example only — not real evidence.",
                "confidence": 0.5,
            }
        ],
        "not_found": ["PLACEHOLDER_OTHER_ID"],
        "abstain": False,
        "overall_reason": "Formatting example only. Do not copy placeholder IDs.",
    }
    return (
        f"EXTRACT-ONLY EVIDENCE TASK (do NOT re-decide competencies).\n"
        f"1. The competency IDs below are ALREADY SELECTED and FIXED. You must not add new IDs and must not drop an ID silently.\n"
        f"2. Allowed/fixed IDs: {', '.join(selected_ids) if selected_ids else '(none)'}.\n"
        f"3. For EACH fixed ID, either:\n"
        f"   - Put it in selected with status FOUND_EXACT and evidence = one exact contiguous substring of FRAGMENT_TEXT that supports it, OR\n"
        f"   - Put it in not_found with status NOT_FOUND (no quote).\n"
        f"4. Do not invent quotes. Do not use competency descriptions as evidence. Do not abstain from the whole task if some IDs lack quotes — mark those NOT_FOUND individually.\n"
        f"5. PLACEHOLDER_ID_NOT_REAL is NOT a real ID — never output it.\n"
        f"6. Return JSON only.\n\n"
        f"FRAGMENT_ID: {fragment_id}\n"
        f"TITLE: {title}\n\n"
        f"FRAGMENT_TEXT:\n{fragment_text}\n\n"
        f"FIXED_SELECTED_COMPETENCIES:\n{chr(10).join(blocks) if blocks else '(none)'}\n\n"
        f"EXAMPLE JSON FORMAT (placeholders only — not a recommendation):\n{json.dumps(example, ensure_ascii=False, indent=2)}\n"
    )


def extract_only_reminders() -> str:
    return (
        "\n\nEXTRACT-ONLY REMINDERS:\n"
        "- Do not re-select or re-rank competencies.\n"
        "- Do not prefer global abstention; mark each fixed ID FOUND_EXACT or NOT_FOUND.\n"
        "- Never invent evidence quotes.\n"
        "- Copy evidence exactly from FRAGMENT_TEXT.\n"
        "- Never output PLACEHOLDER_ID_NOT_REAL.\n"
    )


def legacy_decision_reminders() -> str:
    return (
        "\n\nFINAL DECISION REMINDERS:\n"
        "- The example JSON above illustrates formatting only.\n"
        "- It is not a recommendation to select Candidate 1.\n"
        "- Judge every candidate independently from the fragment text.\n"
        "- Prefer abstention over a weak or unsupported alignment.\n"
        "- Copy evidence exactly, including capitalization and punctuation.\n"
    )


def normalize_selected_objects(parsed: dict[str, Any], allowlist: list[str]) -> list[dict[str, Any]]:
    """Parser-tolerant extraction of selected objects (used verbatim in P6 validation)."""
    allow = set(allowlist)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    raw_sel = parsed.get("selected")
    if raw_sel is None:
        for k in ("selections", "competencies", "results", "items"):
            if isinstance(parsed.get(k), list):
                raw_sel = parsed[k]
                break
    if not isinstance(raw_sel, list):
        raw_sel = []
    for s in raw_sel:
        if isinstance(s, str):
            cid = s.strip()
            if cid in allow and cid not in seen:
                seen.add(cid)
                out.append(
                    {
                        "idnumber": cid,
                        "evidence": [],
                        "reason": "string_id_only",
                        "confidence": 0.0,
                        "_parser": "string_id",
                    }
                )
            continue
        if not isinstance(s, dict):
            continue
        cid = str(s.get("idnumber") or s.get("competency_id") or s.get("id") or s.get("competency") or "").strip()
        if not cid or cid not in allow or cid in seen:
            continue
        status = str(s.get("status") or "").upper()
        if status in {"NOT_FOUND", "MISSING", "ABSENT"}:
            continue
        ev = s.get("evidence")
        if ev is None:
            ev = s.get("quote") or s.get("evidence_quote") or s.get("span")
        if isinstance(ev, str):
            ev = [ev]
        if not isinstance(ev, list):
            ev = []
        ev = [str(x) for x in ev if str(x).strip()]
        raw_conf = s.get("confidence")
        conf = (
            float(raw_conf)
            if isinstance(raw_conf, (int, float)) or str(raw_conf or "").replace(".", "", 1).isdigit()
            else 0.5
        )
        seen.add(cid)
        out.append(
            {
                "idnumber": cid,
                "evidence": ev,
                "reason": str(s.get("reason") or s.get("status") or ""),
                "confidence": conf,
                "_parser": "dict",
            }
        )
    return out
