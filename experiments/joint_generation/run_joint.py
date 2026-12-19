"""UTC417 Joint Generation runner (`J_Q_1024`, December 5 / December 13 protocol).

Restores exact `08e12eb` historical behavior:
  - System + verbatim joint prompt (`experiments/prompts/joint_and_twostage.py`)
  - Ollama `"format": "json"`, `think=False`, `temperature=0.0`, `seed=42`, `num_predict=1024`
  - Strict JSON decoding (rejects truncation, duplicate keys, bad schema, duplicate rows)
  - Literal / whitespace-reconstructed span anchoring (`find_literal_source_spans`)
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
from experiments.prompts.joint_and_twostage import SYSTEM, joint_prompt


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
    ap = argparse.ArgumentParser(description="Run UTC417 Joint Generation (J_Q_1024).")
    ap.add_argument("--data-dir", type=Path, default=REPO_ROOT / "data" / "utc417")
    ap.add_argument("--out-dir", type=Path, default=REPO_ROOT / "results" / "run_joint")
    ap.add_argument("--backend", choices=["ollama", "openai"], default="ollama")
    ap.add_argument("--model", default="qwen3.5:4b")
    ap.add_argument("--host", default="http://127.0.0.1:11434")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--num-predict", type=int, default=1024)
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
        experiment="utc417_joint_J_Q_1024",
        backend=args.backend,
        model=args.model,
        model_digest=client.model_digest,
        prompt_hashes={
            "system": sha256_text(SYSTEM),
            "joint_fn": sha256_text("joint_and_twostage.joint_prompt:v1"),
        },
        dataset_id="utc417",
        dataset_sha256=sha256_file(args.data_dir / "items.jsonl"),
        retrieval_config={"candidate_source": "precomputed_ordered_candidate_ids", "graph_rule": "d2_prefer_child"},
        generation_params={
            "temperature": float(args.temperature),
            "seed": int(args.seed),
            "num_predict": int(args.num_predict),
            "num_ctx": args.num_ctx,
            "think": False,
            "response_format": "json",
        },
    )
    store = LockedCheckpointStore(args.out_dir / "J_Q_1024.jsonl", lock_cfg, key_field="item_id")
    done = store.load_completed()

    preds: dict[str, list[str]] = {}
    for idx, item in enumerate(items, 1):
        iid = item["item_id"]
        if iid in done:
            preds[iid] = done[iid].get("accepted_ids", [])
            continue
        prompt = joint_prompt(item["text"], item["ordered_candidate_ids"], ontology)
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
        obj, status = decode_llm_response(
            content=resp.content,
            transport_status=resp.status,
            done_reason=resp.done_reason,
        )
        selected: list[str] = []
        unauthorized: list[str] = []
        ev: dict[str, list[str]] = {}
        if status == "VALID" and obj is not None:
            selected, unauthorized, st_sel = parse_selected_ids(obj, set(item["ordered_candidate_ids"]))
            if st_sel != "VALID":
                status = st_sel
            else:
                rows, st_ev = parse_evidence_rows(obj)
                if st_ev != "VALID" or rows is None:
                    status = st_ev
                else:
                    ev = rows
                    for cid in selected:
                        ev.setdefault(cid, [])

        if status == "VALID":
            final_anchors, ledger, pre_graph_ids, final_ids = evaluate_common_policy(item, selected, ev, ontology)
        else:
            final_anchors, ledger, pre_graph_ids, final_ids = {}, [], [], []

        rec = {
            "item_id": iid,
            "group_id": item.get("group_id"),
            "arm": "J_Q_1024",
            "status": status,
            "selected_ids": selected,
            "unauthorized_ids": unauthorized,
            "evidence": ev,
            "pre_graph_ids": pre_graph_ids,
            "accepted_ids": final_ids,
            "final_anchors": final_anchors,
            "ledger": ledger,
            "prompt_sha256": sha256_text(prompt),
            "telemetry": resp.to_telemetry_dict(),
        }
        store.append(rec)
        preds[iid] = final_ids
        if idx % 25 == 0 or idx == len(items):
            print(f"[joint] {idx}/{len(items)} status={status} pre_graph={len(pre_graph_ids)} accepted={len(final_ids)}")

    summary: dict[str, Any] = {
        "arm": "J_Q_1024",
        "items_run": len(items),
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
