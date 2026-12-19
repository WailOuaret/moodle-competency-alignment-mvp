"""UTC417 Two-Stage Generation runner (`T_Q_512_512`, December 5 / December 13 protocol).

Restores exact `08e12eb` historical behavior:
  - Stage 1 (selection): `s1_prompt`, `"format": "json"`, `think=False`, `num_predict=512`
  - Selection lock: Stage 2 is skipped when Stage 1 selects nothing; Stage 2 cannot add IDs
    outside the frozen Stage 1 selection
  - Stage 2 (evidence): `s2_prompt`, `"format": "json"`, `think=False`, `num_predict=512`
  - Strict JSON decoding + literal/whitespace span anchoring (`find_literal_source_spans`)
  - Ontology parent-drop graph processing (`d2_prefer_child`)
  - Locked run-configuration checkpoint isolation & transport circuit breaker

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
    sha256_file,
    sha256_text,
)
from experiments.common_policy import (
    decode_llm_response,
    evaluate_common_policy,
    parse_evidence_rows,
    parse_selected_ids,
)
from experiments.evaluation.metrics import score_predictions
from experiments.prompts.joint_and_twostage import SYSTEM, s1_prompt, s2_prompt


def _load_utc417(data_dir: Path) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, list[str]]]:
    items_path = data_dir / "items.jsonl"
    ont_path = data_dir / "ontology.json"
    refs_path = data_dir / "references.json"
    if not items_path.exists() or not ont_path.exists():
        raise FileNotFoundError(
            f"Restricted UTC417 inputs not found in {data_dir}. "
            "UTC417 files are restricted to supervisor review and excluded from the public repository."
        )
    items = [json.loads(line) for line in items_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    ontology = json.loads(ont_path.read_text(encoding="utf-8"))
    refs = json.loads(refs_path.read_text(encoding="utf-8")) if refs_path.exists() else {}
    return items, ontology, refs


def main() -> int:
    ap = argparse.ArgumentParser(description="Run UTC417 Two-Stage Generation (T_Q_512_512).")
    ap.add_argument("--data-dir", type=Path, default=REPO_ROOT / "data" / "utc417")
    ap.add_argument("--out-dir", type=Path, default=REPO_ROOT / "results" / "run_two_stage")
    ap.add_argument("--backend", choices=["ollama", "openai"], default="ollama")
    ap.add_argument("--model", default="qwen3.5:4b")
    ap.add_argument("--host", default="http://127.0.0.1:11434")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--s1-num-predict", type=int, default=512)
    ap.add_argument("--s2-num-predict", type=int, default=512)
    ap.add_argument("--num-ctx", type=int, default=None)
    ap.add_argument("--max-consecutive-transport-failures", type=int, default=5)
    ap.add_argument("--limit", type=int, default=0, help="Optional cap on items for smoke tests (0 = all).")
    args = ap.parse_args()

    items, ontology, refs = _load_utc417(args.data_dir)
    if args.limit > 0:
        items = items[: args.limit]

    client = LLMClient(
        backend=args.backend,
        model=args.model,
        host=args.host,
        max_consecutive_transport_failures=args.max_consecutive_transport_failures,
    )
    lock_cfg = RunLockConfig(
        experiment="utc417_two_stage_T_Q_512_512",
        backend=args.backend,
        model=args.model,
        model_digest=client.model_digest,
        prompt_hashes={
            "system": sha256_text(SYSTEM),
            "s1_fn": sha256_text("joint_and_twostage.s1_prompt:v1"),
            "s2_fn": sha256_text("joint_and_twostage.s2_prompt:v1"),
        },
        dataset_id="utc417",
        dataset_sha256=sha256_file(args.data_dir / "items.jsonl"),
        retrieval_config={"candidate_source": "precomputed_ordered_candidate_ids", "graph_rule": "d2_prefer_child"},
        generation_params={
            "temperature": float(args.temperature),
            "seed": int(args.seed),
            "s1_num_predict": int(args.s1_num_predict),
            "s2_num_predict": int(args.s2_num_predict),
            "num_ctx": args.num_ctx,
            "think": False,
            "response_format": "json",
        },
    )
    store = LockedCheckpointStore(args.out_dir / "T_Q_512_512.jsonl", lock_cfg, key_field="item_id")
    done = store.load_completed()

    preds: dict[str, list[str]] = {}
    physical_calls = 0
    for idx, item in enumerate(items, 1):
        iid = item["item_id"]
        if iid in done:
            preds[iid] = done[iid].get("accepted_ids", [])
            continue
        p1 = s1_prompt(item["text"], item["ordered_candidate_ids"], ontology)
        r1 = client.chat(
            system_prompt=SYSTEM,
            user_prompt=p1,
            temperature=args.temperature,
            seed=args.seed,
            num_predict=args.s1_num_predict,
            num_ctx=args.num_ctx,
            think=False,
            response_format="json",
        )
        physical_calls += 1
        obj1, st1 = decode_llm_response(
            content=r1.content,
            transport_status=r1.status,
            done_reason=r1.done_reason,
        )
        selected: list[str] = []
        unauthorized: list[str] = []
        if st1 == "VALID" and obj1 is not None:
            selected, unauthorized, pst = parse_selected_ids(obj1, set(item["ordered_candidate_ids"]))
            if pst != "VALID":
                st1 = pst

        ev: dict[str, list[str]] = {}
        st2 = "S2_SKIPPED_EMPTY_S1"
        p2 = ""
        r2_telemetry: dict[str, Any] | None = None
        if st1 == "VALID" and selected:
            p2 = s2_prompt(item["text"], selected, ontology)
            r2 = client.chat(
                system_prompt=SYSTEM,
                user_prompt=p2,
                temperature=args.temperature,
                seed=args.seed,
                num_predict=args.s2_num_predict,
                num_ctx=args.num_ctx,
                think=False,
                response_format="json",
            )
            physical_calls += 1
            r2_telemetry = r2.to_telemetry_dict()
            obj2, st2 = decode_llm_response(
                content=r2.content,
                transport_status=r2.status,
                done_reason=r2.done_reason,
            )
            if st2 == "VALID" and obj2 is not None:
                rows, est = parse_evidence_rows(obj2)
                if est != "VALID" or rows is None:
                    st2 = est
                else:
                    ev = rows
                    for cid in selected:
                        ev.setdefault(cid, [])

        if st1 == "VALID":
            final_anchors, ledger, pre_graph_ids, final_ids = evaluate_common_policy(item, selected, ev, ontology)
        else:
            final_anchors, ledger, pre_graph_ids, final_ids = {}, [], [], []

        rec = {
            "item_id": iid,
            "group_id": item.get("group_id"),
            "arm": "T_Q_512_512",
            "s1_status": st1,
            "s2_status": st2,
            "selected_ids": selected,
            "unauthorized_ids": unauthorized,
            "evidence": ev,
            "pre_graph_ids": pre_graph_ids,
            "accepted_ids": final_ids,
            "final_anchors": final_anchors,
            "ledger": ledger,
            "prompt_s1_sha256": sha256_text(p1),
            "prompt_s2_sha256": sha256_text(p2) if p2 else None,
            "telemetry_s1": r1.to_telemetry_dict(),
            "telemetry_s2": r2_telemetry,
        }
        store.append(rec)
        preds[iid] = final_ids
        if idx % 25 == 0 or idx == len(items):
            print(
                f"[two_stage] {idx}/{len(items)} s1={st1} s2={st2} "
                f"selected={len(selected)} accepted={len(final_ids)}"
            )

    summary: dict[str, Any] = {
        "arm": "T_Q_512_512",
        "items_run": len(items),
        "new_physical_calls": physical_calls,
        "run_lock": lock_cfg.to_dict(),
    }
    if refs:
        subset_refs = {it["item_id"]: refs[it["item_id"]] for it in items if it["item_id"] in refs}
        summary["metrics"] = score_predictions(preds, subset_refs)
    (args.out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
