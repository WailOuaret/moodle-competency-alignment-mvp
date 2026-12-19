"""Historical UTC417 Evidence Recovery runner (December 13 Report, Section 1).

Supports both:
  - Mode A (`--mode archived`): Independently scores the archived UTC417 recovery
    predictions (`Before recovery: TP=100, FP=75, FN=245, micro-F1=0.3846` ->
    `After recovery: TP=123, FP=95, FN=222, micro-F1=0.4369`).
  - Mode B (`--mode full`): Runs genuine fresh-inference evidence recovery starting from
    an initial locked two-stage run (defaulting to archived `T_Q_512_512.jsonl`, or a
    fresh `run_two_stage.py` output passed via `--initial-jsonl`):
      1. Keeps the Stage-1 selection `S(x)` fixed (cannot add IDs outside `S(x)`).
      2. Preserves all previously valid anchored evidence `E0` untouched.
      3. Identifies unresolved IDs `U = [cid in S(x) if cid not in pre_graph_accepted]`.
      4. Supplies competency definitions and the source passage again via the verbatim
         `repair_prompt` (or generic re-extract when `--recovery-mode generic`), decodes
         strictly, merges non-destructively (`E0 U E_new`), anchors via
         `find_literal_source_spans`, and applies `d2_prefer_child`.

Requires restricted UTC417 inputs (`data/utc417/`).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from experiments.common_llm import (
    LLMClient,
    LockedCheckpointStore,
    RunLockConfig,
    load_jsonl_checkpoint,
    sha256_file,
    sha256_text,
)
from experiments.common_policy import (
    decode_llm_response,
    evaluate_common_policy,
    parse_evidence_rows,
)
from experiments.evaluation.metrics import score_predictions
from experiments.prompts.joint_and_twostage import SYSTEM, generic_reextract_prompt, repair_prompt


def run_archived(data_dir: Path, out_dir: Path) -> dict[str, Any]:
    refs_path = data_dir / "references.json"
    rec_path = data_dir / "archived_utc417_recovery.json"
    if not refs_path.exists() or not rec_path.exists():
        raise FileNotFoundError(
            f"Restricted UTC417 recovery archive not found in {data_dir}. "
            "UTC417 files are restricted to supervisor review and excluded from the public repository."
        )
    refs = json.loads(refs_path.read_text(encoding="utf-8"))
    replay = json.loads(rec_path.read_text(encoding="utf-8"))
    before = score_predictions(replay["r0"], refs)
    after = score_predictions(replay["epoch2_D0_LEGACY_STRICT"], refs)
    summary = {
        "mode": "archived",
        "dataset": "UTC417",
        "before_recovery": before,
        "after_recovery": after,
        "delta_tp": after["tp"] - before["tp"],
        "delta_fp": after["fp"] - before["fp"],
        "delta_micro_f1": round(after["micro_f1"] - before["micro_f1"], 6),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary_archived.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def run_full(args: argparse.Namespace) -> dict[str, Any]:
    items_path = args.data_dir / "items.jsonl"
    ont_path = args.data_dir / "ontology.json"
    refs_path = args.data_dir / "references.json"
    initial_path = args.initial_jsonl or (args.data_dir / "archived_T_Q_512_512.jsonl")
    if not items_path.exists() or not ont_path.exists() or not initial_path.exists():
        raise FileNotFoundError(
            f"Missing UTC417 fresh recovery inputs in {args.data_dir} / {initial_path}."
        )
    items = [json.loads(line) for line in items_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    ontology = json.loads(ont_path.read_text(encoding="utf-8"))
    refs = json.loads(refs_path.read_text(encoding="utf-8")) if refs_path.exists() else {}
    initial_map = load_jsonl_checkpoint(initial_path, key_field="item_id")

    if args.only_eligible:
        items = [
            it
            for it in items
            if it["item_id"] in initial_map
            and any(
                cid not in set(initial_map[it["item_id"]].get("pre_graph_ids") or [])
                for cid in (initial_map[it["item_id"]].get("selected_ids") or [])
            )
        ]
    if args.limit > 0:
        items = items[: args.limit]

    client = LLMClient(
        backend=args.backend,
        model=args.model,
        host=args.host,
        max_consecutive_transport_failures=args.max_consecutive_transport_failures,
    )
    lock_cfg = RunLockConfig(
        experiment=f"utc417_evidence_recovery_{args.recovery_mode}",
        backend=args.backend,
        model=args.model,
        model_digest=client.model_digest,
        prompt_hashes={
            "system": sha256_text(SYSTEM),
            "repair_fn": sha256_text(f"joint_and_twostage.{args.recovery_mode}_prompt:v1"),
        },
        dataset_id="utc417",
        dataset_sha256=sha256_file(items_path) + ":" + sha256_file(initial_path),
        retrieval_config={
            "initial_source": initial_path.name,
            "recovery_mode": args.recovery_mode,
            "non_destructive_merge": True,
            "graph_rule": "d2_prefer_child",
        },
        generation_params={
            "temperature": float(args.temperature),
            "seed": int(args.seed),
            "num_predict": int(args.num_predict),
            "num_ctx": args.num_ctx,
            "think": False,
            "response_format": "json",
        },
    )
    store = LockedCheckpointStore(
        args.out_dir / f"UTC417_RECOVERY_{args.recovery_mode}.jsonl", lock_cfg, key_field="item_id"
    )
    done = store.load_completed()

    before_preds: dict[str, list[str]] = {}
    after_preds: dict[str, list[str]] = {}
    physical_calls = 0
    eligible_items = 0

    for idx, item in enumerate(items, 1):
        iid = item["item_id"]
        init_rec = initial_map.get(iid)
        if init_rec is None:
            continue
        selected = list(init_rec.get("selected_ids") or [])
        prior_ev = {k: list(v) for k, v in (init_rec.get("evidence") or {}).items()}
        for cid in selected:
            prior_ev.setdefault(cid, [])
        # Re-evaluate prior state using exact common policy so pre_graph_ids is guaranteed consistent
        _, _, prior_pre_graph, prior_final = evaluate_common_policy(item, selected, prior_ev, ontology)
        before_preds[iid] = prior_final

        if iid in done:
            after_preds[iid] = done[iid].get("accepted_ids", [])
            continue

        unresolved = [cid for cid in selected if cid not in set(prior_pre_graph)]
        merged_ev = {k: list(v) for k, v in prior_ev.items()}
        status = "NO_REPAIR_NEEDED"
        prompt_hash: str | None = None
        telemetry: dict[str, Any] | None = None

        if unresolved:
            eligible_items += 1
            if args.recovery_mode == "target":
                prompt = repair_prompt(item["text"], unresolved, ontology)
            else:
                prompt = generic_reextract_prompt(item["text"], selected, ontology)
            prompt_hash = sha256_text(prompt)
            resp = client.chat(
                system_prompt=SYSTEM,
                user_prompt=prompt,
                temperature=args.temperature,
                seed=args.seed,
                num_predict=args.num_predict,
                num_ctx=args.num_ctx,
                think=False,
                response_format="json",
            )
            physical_calls += 1
            telemetry = resp.to_telemetry_dict()
            obj, status = decode_llm_response(
                content=resp.content,
                transport_status=resp.status,
                done_reason=resp.done_reason,
            )
            if status == "VALID" and obj is not None:
                rows, est = parse_evidence_rows(obj)
                if est != "VALID" or rows is None:
                    status = est
                else:
                    # Non-destructive merge: NEVER overwrite already-valid evidence; only fill unresolved IDs.
                    for cid in unresolved:
                        if cid in rows and rows[cid]:
                            merged_ev[cid] = rows[cid]

        final_anchors, ledger, after_pre_graph, after_final = evaluate_common_policy(
            item, selected, merged_ev, ontology
        )
        # Invariant: recovery cannot introduce any competency outside frozen selection `selected`.
        assert set(after_final) <= set(selected)
        rec = {
            "item_id": iid,
            "group_id": item.get("group_id"),
            "arm": f"UTC417_RECOVERY_{args.recovery_mode}",
            "status": status,
            "selected_ids": selected,
            "prior_pre_graph_ids": prior_pre_graph,
            "prior_accepted_ids": prior_final,
            "unresolved_ids": unresolved,
            "merged_evidence": merged_ev,
            "pre_graph_ids": after_pre_graph,
            "accepted_ids": after_final,
            "final_anchors": final_anchors,
            "ledger": ledger,
            "prompt_sha256": prompt_hash,
            "telemetry": telemetry,
        }
        store.append(rec)
        after_preds[iid] = after_final
        if idx % 25 == 0 or idx == len(items):
            print(
                f"[utc417_recovery] {idx}/{len(items)} unresolved={len(unresolved)} "
                f"status={status} before={len(prior_final)} after={len(after_final)}"
            )

    summary: dict[str, Any] = {
        "mode": "full",
        "recovery_mode": args.recovery_mode,
        "items_run": len(items),
        "eligible_items_called": eligible_items,
        "new_physical_calls": physical_calls,
        "run_lock": lock_cfg.to_dict(),
    }
    if refs:
        subset_refs = {it["item_id"]: refs[it["item_id"]] for it in items if it["item_id"] in refs}
        summary["before_metrics"] = score_predictions(before_preds, subset_refs)
        summary["after_metrics"] = score_predictions(after_preds, subset_refs)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "summary_full.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="UTC417 Evidence Recovery (Mode A archived + Mode B fresh inference).")
    ap.add_argument("--mode", choices=["archived", "full"], default="archived")
    ap.add_argument("--data-dir", type=Path, default=REPO_ROOT / "data" / "utc417")
    ap.add_argument(
        "--initial-jsonl",
        type=Path,
        default=None,
        help="Initial locked two-stage JSONL (defaults to data/utc417/archived_T_Q_512_512.jsonl).",
    )
    ap.add_argument("--recovery-mode", choices=["target", "generic"], default="target")
    ap.add_argument("--out-dir", type=Path, default=REPO_ROOT / "results" / "run_utc417_recovery")
    ap.add_argument("--backend", choices=["ollama", "openai"], default="ollama")
    ap.add_argument("--model", default="qwen3.5:4b")
    ap.add_argument("--host", default="http://127.0.0.1:11434")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--num-predict", type=int, default=512)
    ap.add_argument("--num-ctx", type=int, default=None)
    ap.add_argument("--max-consecutive-transport-failures", type=int, default=5)
    ap.add_argument("--only-eligible", action="store_true", help="Restrict --limit to items with unresolved IDs.")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    if args.mode == "archived":
        summary = run_archived(args.data_dir, args.out_dir)
    else:
        summary = run_full(args)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
