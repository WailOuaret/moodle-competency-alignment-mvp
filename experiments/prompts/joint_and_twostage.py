"""Exact historical prompts for UTC417 Joint vs. Two-Stage, Repair, and Factorial experiments.

Preserved verbatim from commit 08e12eb (campaign 20261205T042017Z):
  - Joint generation (J_Q_1024): joint_prompt (num_predict=1024)
  - Two-stage generation (T_Q_512_512): s1_prompt (num_predict=512) + s2_prompt (num_predict=512)
  - Targeted repair & generic re-extraction: repair_prompt, generic_reextract_prompt
  - Factorial span / categorical ablations: factorial_prompt
"""

from __future__ import annotations

import hashlib

SHARED = (
    "Identify competencies that this fragment directly teaches, practices or assesses.\n"
    "A related subject, contextual mention or broad course topic alone is insufficient.\n"
    "Use only supplied candidate identifiers. Do not infer missing instructional content.\n"
    "Select zero or more candidates; an empty selection is valid.\n"
    "Return only the specified JSON structure.\n"
    "For supporting evidence use contiguous verbatim passages from the provided source.\n"
    "If a selected competency has no usable passage, preserve its identifier and return\n"
    "an empty evidence list; do not fabricate a quote or replace the competency."
)

SYSTEM = "Return only compact valid JSON. No prose or markdown."


def _defs(ids: list[str], ont: dict) -> str:
    lines = []
    for cid in ids:
        m = ont.get(cid) or {}
        label = m.get("label") or m.get("label_en") or cid
        desc = m.get("description") or ""
        lines.append(f"- {cid}: {label}. {desc}")
    return "\n".join(lines)


def joint_prompt(text: str, ids: list[str], ont: dict) -> str:
    return (
        SHARED
        + "\n\n"
        'JSON schema: {"selected_ids":["ID"],"evidence":[{"id":"ID","quotes":["exact source words"]}]}\n'
        "Every selected_ids entry must appear exactly once in evidence (quotes may be empty).\n\n"
        "CANDIDATES:\n"
        + _defs(ids, ont)
        + "\n\nSOURCE:\n"
        + text
    )


def s1_prompt(text: str, ids: list[str], ont: dict) -> str:
    return (
        SHARED.split("For supporting evidence")[0].strip()
        + "\n"
        'JSON schema: {"selected_ids":["ID"]}\n\n'
        "CANDIDATES:\n"
        + _defs(ids, ont)
        + "\n\nSOURCE:\n"
        + text
    )


def s2_prompt(text: str, frozen: list[str], ont: dict) -> str:
    return (
        "Provide supporting quotations for each frozen competency ID.\n"
        "Use contiguous verbatim passages from the source only.\n"
        "If no usable passage exists, return an empty quotes list for that ID.\n"
        "Do not add or replace competency IDs.\n"
        'JSON schema: {"evidence":[{"id":"ID","quotes":["exact source words"]}]}\n'
        "Return exactly one evidence row per frozen ID.\n\n"
        "FROZEN COMPETENCIES:\n"
        + _defs(frozen, ont)
        + "\n\nSOURCE:\n"
        + text
    )


def repair_prompt(text: str, unresolved: list[str], ont: dict) -> str:
    return (
        "Repair missing or invalid evidence for the unresolved frozen competency IDs only.\n"
        "Do not change the competency set. Use contiguous verbatim source passages.\n"
        "Empty quotes are allowed when no usable passage exists.\n"
        'JSON: {"evidence":[{"id":"ID","quotes":["exact source words"]}]}\n\n'
        "UNRESOLVED IDS:\n"
        + _defs(unresolved, ont)
        + "\n\nSOURCE:\n"
        + text
    )


def generic_reextract_prompt(text: str, frozen: list[str], ont: dict) -> str:
    return (
        "Re-extract supporting quotations for the entire frozen competency set.\n"
        "Do not add or replace IDs. Contiguous verbatim source passages only.\n"
        'JSON: {"evidence":[{"id":"ID","quotes":["exact source words"]}]}\n\n'
        "FROZEN COMPETENCIES:\n"
        + _defs(frozen, ont)
        + "\n\nSOURCE:\n"
        + text
    )


def factorial_prompt(
    text: str,
    frozen: list[str],
    ont: dict,
    *,
    spans: dict | None = None,
    categorical: bool = False,
) -> str:
    if spans is None:
        base = (
            "Provide supporting quotations for each frozen competency.\n"
            "Contiguous verbatim source passages only. Empty quotes allowed.\n"
        )
        schema = '{"evidence":[{"id":"ID","quotes":["exact source words"]'
        if categorical:
            schema += ',"decision":"DIRECT|PARTIAL|NONE|UNCERTAIN"'
        schema += "}]}"
        body = base + f"JSON: {schema}\n"
        if categorical:
            body += (
                "DIRECT=direct complete support; PARTIAL=some but insufficient support; "
                "NONE=no supporting evidence; UNCERTAIN=cannot determine.\n"
                "Always provide any identified passage even if PARTIAL/UNCERTAIN; empty if NONE.\n"
                "Automatic acceptance requires DIRECT + valid anchor.\n"
            )
        return body + "\nFROZEN:\n" + _defs(frozen, ont) + "\n\nSOURCE:\n" + text

    span_lines = "\n".join(f"{sid}: {spans[sid]['text']}" for sid in spans)
    schema = '{"evidence":[{"id":"ID","span_ids":["s000"]'
    if categorical:
        schema += ',"decision":"DIRECT|PARTIAL|NONE|UNCERTAIN"'
    schema += "}]}"
    body = (
        "Select supporting predefined source-span IDs for each frozen competency.\n"
        "Reconstruct evidence only from provided span IDs. Empty span_ids allowed.\n"
        f"JSON: {schema}\n"
    )
    if categorical:
        body += (
            "DIRECT/PARTIAL/NONE/UNCERTAIN as defined; acceptance requires DIRECT + valid spans.\n"
            "Provide span_ids even for PARTIAL/UNCERTAIN when any candidate span exists.\n"
        )
    return body + "\nFROZEN:\n" + _defs(frozen, ont) + "\n\nSPANS:\n" + span_lines


PROMPT_HASHES = {
    "SHARED": hashlib.sha256(SHARED.encode("utf-8")).hexdigest(),
    "SYSTEM": hashlib.sha256(SYSTEM.encode("utf-8")).hexdigest(),
}
