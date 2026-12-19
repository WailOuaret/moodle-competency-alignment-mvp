"""P6 Targeted Evidence Recovery runner (76 UTC fragments, 101 links).

Mirrors `p6_regeneration.py` verbatim:
  - Mode A (`--mode archived`): Independently reports the archived P6 physical ledger
    (`E0`, `J`, `J_L`, `T`, `R`, `DL`) from `data/evidence_recovery/p6_archived_results.json`.
  - Mode B (`--mode full`): Runs genuine fresh LLM calls for `J`, `T`, and `R` (plus offline
    `J_L` selection lock and deterministic lexical lookup `DL`) using the exact verbatim
    prompts in `experiments/prompts/evidence_recovery_prompts.py`:
      * `J`: `build_one_pass_prompt` + `legacy_decision_reminders` over H1 top-5 candidates
      * `J_L`: offline restriction of `J`'s accepted IDs to frozen `S1`
      * `T`: `build_e2_extract_only_prompt` + `extract_only_reminders` over all `S1` IDs
      * `R`: preserves valid `E0` evidence unchanged + calls `build_e2_extract_only_prompt`
        only for unresolved `S1 \\ E0` IDs
      * `DL`: deterministic lexical sentence overlap lookup (zero model calls)
    Uses `normalize_selected_objects` + `find_literal_source_spans` anchoring, locked
    run-configuration checkpoint isolation, transport circuit breaker, and full telemetry.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "src"))

from experiments.common_llm import (
    LLMClient,
    LockedCheckpointStore,
    RunLockConfig,
    sha256_file,
    sha256_text,
)
from experiments.common_policy import anchor_quotes_strict, decode_llm_response
from experiments.prompts.evidence_recovery_prompts import (
    build_e2_extract_only_prompt,
    build_one_pass_prompt,
    extract_only_reminders,
    legacy_decision_reminders,
    normalize_selected_objects,
)

TOKEN_RE = re.compile(r"[A-Za-zÀ-ÿ0-9_]+")
SENT_SPLIT_RE = re.compile(r"(?<=[.!?\n])\s+")


def _deterministic_lookup_sentence(fragment_text: str, comp_meta: dict[str, Any]) -> str | None:
    """Deterministic lookup (DL): highest token-overlap sentence in fragment_text (no LLM call)."""
    comp_text = f"{comp_meta.get('shortname') or ''} {comp_meta.get('description') or ''}"
    q_toks = {t.lower() for t in TOKEN_RE.findall(comp_text) if len(t) > 2}
    sents = [s.strip() for s in SENT_SPLIT_RE.split(fragment_text) if len(s.strip()) >= 4]
    if not sents:
        sents = [fragment_text.strip()] if fragment_text.strip() else []
    if not sents:
        return None
    best = max(
        sents,
        key=lambda s: (len(q_toks & {t.lower() for t in TOKEN_RE.findall(s)}), -len(s)),
    )
    return best


def _validate_p6_response(
    *,
    content: str,
    transport_status: str,
    done_reason: str | None,
    fragment_text: str,
    allowlist: list[str],
) -> tuple[str, list[str], list[str], dict[str, list[str]]]:
    """Decode response via strict JSON + normalize_selected_objects + find_literal_source_spans."""
    obj, status = decode_llm_response(
        content=content,
        transport_status=transport_status,
        done_reason=done_reason,
    )
    if status != "VALID" or obj is None:
        return status, [], [], {}
    objs = normalize_selected_objects(obj, allowlist)
    raw_selected = [o["idnumber"] for o in objs]
    ev_by_id = {o["idnumber"]: list(o["evidence"]) for o in objs}
    allow_set = set(allowlist)
    accepted: list[str] = []
    for cid in raw_selected:
        anchors, _ = anchor_quotes_strict(fragment_text, ev_by_id.get(cid, []), allow_set, cid)
        if anchors:
            accepted.append(cid)
    return "VALID", raw_selected, accepted, ev_by_id


def score_archived_p6(data_dir: Path, out_dir: Path) -> dict[str, Any]:
    results_path = data_dir / "p6_archived_results.json"
    calls_path = data_dir / "p6_archived_calls.jsonl"
    if not results_path.exists():
        raise FileNotFoundError(
            f"Restricted P6 archive not found in {data_dir}. "
            "UTC fragment texts and P6 ledgers are restricted to supervisor review."
        )
    archived = json.loads(results_path.read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "mode": "archived",
        "protocol": "P6_76_fragments_101_links",
        "n_fragments": archived.get("n_fragments", 76),
        "s1_ids_total": archived.get("S1_ids_total", 101),
        "valid_s1_links": {
            "E0": archived["E0_S1_ids_with_accepted_evidence"],
            "J_L": archived["J_L_S1_ids_with_accepted_evidence"],
            "T": archived["T_S1_ids_with_accepted_evidence"],
            "R": archived["R_S1_ids_with_accepted_evidence"],
            "DL": archived["DL_S1_ids_with_accepted_evidence"],
        },
        "assoc": {
            k: archived[f"assoc_{k}"] for k in ("E0", "J", "J_L", "T", "R", "DL")
        },
        "calls_jsonl_rows": sum(1 for _ in calls_path.open(encoding="utf-8")) if calls_path.exists() else 0,
    }
    (out_dir / "p6_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def run_full_p6(args: argparse.Namespace) -> dict[str, Any]:
    pairs_path = args.data_dir / "p6_fragments.jsonl"
    ont_path = REPO_ROOT / "data" / "utc417" / "ontology.json"
    if not pairs_path.exists() or not ont_path.exists():
        raise FileNotFoundError(
            f"Restricted P6 fragment file ({pairs_path}) or UTC ontology ({ont_path}) not found."
        )
    fragments = [json.loads(line) for line in pairs_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    ontology = json.loads(ont_path.read_text(encoding="utf-8"))
    if args.limit > 0:
        fragments = fragments[: args.limit]

    client = LLMClient(
        backend=args.backend,
        model=args.model,
        host=args.host,
        max_consecutive_transport_failures=args.max_consecutive_transport_failures,
    )
    lock_cfg = RunLockConfig(
        experiment="p6_evidence_recovery",
        backend=args.backend,
        model=args.model,
        model_digest=client.model_digest,
        prompt_hashes={
            "one_pass": sha256_text("evidence_recovery_prompts.build_one_pass_prompt+legacy_decision_reminders:v1"),
            "extract_only": sha256_text("evidence_recovery_prompts.build_e2_extract_only_prompt+extract_only_reminders:v1"),
        },
        dataset_id="p6_76_fragments",
        dataset_sha256=sha256_file(pairs_path),
        retrieval_config={"arms": ["E0", "J", "J_L", "T", "R", "DL"]},
        generation_params={
            "temperature": float(args.temperature),
            "seed": int(args.seed),
            "num_predict": int(args.num_predict),
            "num_ctx": args.num_ctx,
            "think": False,
            "response_format": "json",
        },
    )
    store = LockedCheckpointStore(args.out_dir / "p6_full_calls.jsonl", lock_cfg, key_field="call_key")
    done = store.load_completed()

    arm_stats: dict[str, dict[str, int]] = {
        a: {"calls": 0, "valid_json": 0, "links_total": 0, "links_anchored": 0}
        for a in ("E0", "J", "J_L", "T", "R", "DL")
    }

    for idx, frag in enumerate(fragments, 1):
        fid = frag["item_id"]
        text = frag["text"]
        title = frag.get("title") or fid
        cand_ids = list(frag["candidate_ids"])
        locked_ids = list(frag["locked_ids"])
        e0_ids = list(frag.get("e0_accepted_ids") or [])
        missing_ids = list(frag.get("missing_ids") or [c for c in locked_ids if c not in set(e0_ids)])

        meta_by_id = {
            cid: {
                "shortname": ontology.get(cid, {}).get("shortname", cid),
                "description_text": ontology.get(cid, {}).get("description", ""),
            }
            for cid in set(cand_ids) | set(locked_ids)
        }
        cand_dicts = [
            {
                "rank": rank,
                "idnumber": cid,
                "shortname": meta_by_id[cid]["shortname"],
                "description_text": meta_by_id[cid]["description_text"],
            }
            for rank, cid in enumerate(cand_ids, 1)
        ]

        # E0 baseline (prior accepted evidence)
        arm_stats["E0"]["links_total"] += len(locked_ids)
        arm_stats["E0"]["links_anchored"] += len(set(e0_ids) & set(locked_ids))

        # LLM arms: J, T, R (R only called when missing_ids non-empty)
        prompts_map: dict[str, tuple[str, list[str]] | None] = {
            "J": (
                build_one_pass_prompt(
                    fragment_id=fid,
                    fragment_text=text,
                    title=title,
                    candidates=cand_dicts,
                    instruction_mode="hierarchy",
                    two_stage_selection_only=False,
                )
                + legacy_decision_reminders(),
                cand_ids,
            ),
            "T": (
                build_e2_extract_only_prompt(
                    fragment_id=fid,
                    fragment_text=text,
                    title=title,
                    selected_ids=locked_ids,
                    meta_by_id=meta_by_id,
                )
                + extract_only_reminders(),
                locked_ids,
            ),
            "R": (
                build_e2_extract_only_prompt(
                    fragment_id=fid,
                    fragment_text=text,
                    title=title,
                    selected_ids=missing_ids,
                    meta_by_id=meta_by_id,
                )
                + extract_only_reminders(),
                missing_ids,
            )
            if missing_ids
            else None,
        }

        j_accepted: list[str] = []
        r_new_accepted: list[str] = []
        for arm in ("J", "T", "R"):
            entry = prompts_map[arm]
            if entry is None:
                continue
            prompt_text, allowlist = entry
            call_key = f"{fid}::{arm}"
            if call_key in done:
                rec = done[call_key]
            else:
                resp = client.chat(
                    system_prompt=None,
                    user_prompt=prompt_text,
                    temperature=args.temperature,
                    seed=args.seed,
                    num_predict=args.num_predict,
                    num_ctx=args.num_ctx,
                    think=False,
                    response_format="json",
                )
                status, raw_sel, acc, ev_map = _validate_p6_response(
                    content=resp.content,
                    transport_status=resp.status,
                    done_reason=resp.done_reason,
                    fragment_text=text,
                    allowlist=allowlist,
                )
                rec = {
                    "call_key": call_key,
                    "item_id": fid,
                    "arm": arm,
                    "status": status,
                    "raw_selected": raw_sel,
                    "locked_ids": locked_ids,
                    "anchored_ids": acc,
                    "evidence": ev_map,
                    "prompt_sha256": sha256_text(prompt_text),
                    "telemetry": resp.to_telemetry_dict(),
                }
                store.append(rec)
                done[call_key] = rec
            arm_stats[arm]["calls"] += 1
            if rec["status"] == "VALID":
                arm_stats[arm]["valid_json"] += 1
            if arm == "J":
                j_accepted = list(rec.get("anchored_ids") or [])
                arm_stats["J"]["links_total"] += len(locked_ids)
                arm_stats["J"]["links_anchored"] += len(set(j_accepted) & set(locked_ids))
            elif arm == "T":
                arm_stats["T"]["links_total"] += len(locked_ids)
                arm_stats["T"]["links_anchored"] += len(set(rec.get("anchored_ids") or []) & set(locked_ids))
            elif arm == "R":
                r_new_accepted = list(rec.get("anchored_ids") or [])

        # J_L: offline selection lock applied to J
        arm_stats["J_L"]["links_total"] += len(locked_ids)
        arm_stats["J_L"]["links_anchored"] += len(set(j_accepted) & set(locked_ids))

        # R total: E0 valid evidence preserved unchanged U R newly anchored
        arm_stats["R"]["links_total"] += len(locked_ids)
        arm_stats["R"]["links_anchored"] += len((set(e0_ids) | set(r_new_accepted)) & set(locked_ids))

        # DL: deterministic lookup for missing_ids (zero LLM calls)
        dl_acc = set(e0_ids) & set(locked_ids)
        for cid in missing_ids:
            sent = _deterministic_lookup_sentence(text, ontology.get(cid, {}))
            if sent:
                anchors, _ = anchor_quotes_strict(text, [sent], set(locked_ids), cid)
                if anchors:
                    dl_acc.add(cid)
        arm_stats["DL"]["links_total"] += len(locked_ids)
        arm_stats["DL"]["links_anchored"] += len(dl_acc)

        if idx % 10 == 0 or idx == len(fragments):
            print(f"[p6] {idx}/{len(fragments)} fragments processed")

    summary = {
        "mode": "full",
        "fragments_run": len(fragments),
        "arm_stats": arm_stats,
        "run_lock": lock_cfg.to_dict(),
    }
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "p6_full_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="P6 Evidence Recovery (Mode A archived + Mode B fresh).")
    ap.add_argument("--mode", choices=["archived", "full"], default="archived")
    ap.add_argument("--data-dir", type=Path, default=REPO_ROOT / "data" / "evidence_recovery")
    ap.add_argument("--out-dir", type=Path, default=REPO_ROOT / "results" / "run_p6_recovery")
    ap.add_argument("--backend", choices=["ollama", "openai"], default="ollama")
    ap.add_argument("--model", default="qwen3.5:4b")
    ap.add_argument("--host", default="http://127.0.0.1:11434")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--num-predict", type=int, default=2048)
    ap.add_argument("--num-ctx", type=int, default=None)
    ap.add_argument("--max-consecutive-transport-failures", type=int, default=5)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    if args.mode == "archived":
        summary = score_archived_p6(args.data_dir, args.out_dir)
    else:
        summary = run_full_p6(args)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
