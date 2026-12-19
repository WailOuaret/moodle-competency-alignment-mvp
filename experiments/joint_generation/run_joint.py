#!/usr/bin/env python3
"""Mode B runner for UTC417 Joint Generation (J_Q_1024, Table 3).

Supports reproducing the default December 13 model (qwen3.5:4b via Ollama) or evaluating
any additional compatible LLM (--model, --backend ollama|openai_compatible) under the
identical candidate lists, verbatim prompts, exact-substring anchoring, and evaluation protocol.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "experiments"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "prompts"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "evaluation"))

from common_llm import PortableLLMClient, append_checkpoint, load_checkpoint  # noqa: E402
from joint_and_twostage import SYSTEM, joint_prompt  # noqa: E402
from metrics import per_item_counts, pooled, prf  # noqa: E402


def parse_and_anchor_joint(content: str | None, source_text: str, candidates: list[str]) -> dict[str, Any]:
    """Decode joint JSON and enforce exact contiguous source-substring anchoring."""
    if not content:
        return {"status": "EMPTY", "selected_ids": [], "accepted_ids": [], "evidence": {}, "unauthorized_ids": []}
    s = content.strip()
    if s.startswith("```"):
        s = "\n".join(line for line in s.splitlines() if not line.strip().startswith("```"))
    try:
        obj = json.loads(s[s.find("{") : s.rfind("}") + 1])
    except Exception:  # noqa: BLE001
        return {"status": "INVALID_JSON", "selected_ids": [], "accepted_ids": [], "evidence": {}, "unauthorized_ids": []}

    cand_set = set(candidates)
    raw_sel = [str(x).strip() for x in (obj.get("selected_ids") or []) if str(x).strip()]
    unauthorized = [x for x in raw_sel if x not in cand_set]
    selected = list(dict.fromkeys(x for x in raw_sel if x in cand_set))
    ev_map: dict[str, list[str]] = {}
    for row in obj.get("evidence") or []:
        if isinstance(row, dict):
            cid = str(row.get("id") or "").strip()
            quotes = [str(q) for q in (row.get("quotes") or []) if isinstance(q, str) and q.strip()]
            if cid in cand_set:
                ev_map[cid] = [q for q in quotes if q in source_text]
    accepted = [cid for cid in selected if ev_map.get(cid)]
    return {
        "status": "VALID",
        "selected_ids": selected,
        "accepted_ids": accepted,
        "evidence": {cid: ev_map.get(cid, []) for cid in selected},
        "unauthorized_ids": unauthorized,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run UTC417 Joint Generation (J_Q_1024).")
    parser.add_argument("--data-dir", type=Path, required=True, help="Directory with ITEMS.jsonl, ONTOLOGY.json, REFERENCES.scoring_only.json")
    parser.add_argument("--out", type=Path, required=True, help="Output JSONL checkpoint file.")
    parser.add_argument("--backend", choices=["ollama", "openai_compatible"], default="ollama")
    parser.add_argument("--host", type=str, default=None, help="Ollama host or OpenAI-compatible base URL.")
    parser.add_argument("--model", type=str, default="qwen3.5:4b")
    parser.add_argument("--num-predict", type=int, default=1024)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--limit", type=int, default=0, help="Optional item cap for smoke tests (0 = full 417).")
    args = parser.parse_args()

    items = [json.loads(l) for l in (args.data_dir / "ITEMS.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    ont = json.loads((args.data_dir / "ONTOLOGY.json").read_text(encoding="utf-8"))
    if args.limit > 0:
        items = items[: args.limit]

    done = load_checkpoint(args.out)
    client = PortableLLMClient(backend=args.backend, model=args.model, host=args.host)
    for it in items:
        iid = it["item_id"]
        ck = f"J_Q_1024|{iid}"
        if ck in done:
            continue
        text = it.get("source_text") or it.get("text") or ""
        cands = list(it.get("ordered_candidate_ids") or it["candidates"])
        prompt = joint_prompt(text, cands, ont)
        resp = client.chat(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
            temperature=0.0,
            seed=args.seed,
            num_predict=args.num_predict,
            think=False,
        )
        decoded = parse_and_anchor_joint(resp["content"], text, cands) if resp["status"] == "SUCCEEDED" else {
            "status": resp["status"],
            "selected_ids": [],
            "accepted_ids": [],
            "evidence": {},
            "unauthorized_ids": [],
        }
        rec = {
            "checkpoint_key": ck,
            "arm": "J_Q_1024",
            "model": args.model,
            "item_id": iid,
            "group_id": it.get("group_id"),
            "elapsed_s": resp["elapsed_s"],
            "error": resp["error"],
            **decoded,
        }
        append_checkpoint(args.out, rec)
        done[ck] = rec

    refs_path = args.data_dir / "REFERENCES.scoring_only.json"
    if refs_path.exists():
        refs = {k: set(v) for k, v in json.loads(refs_path.read_text(encoding="utf-8")).items()}
        iids = [it["item_id"] for it in items]
        preds = {iid: done[f"J_Q_1024|{iid}"]["accepted_ids"] for iid in iids}
        c = per_item_counts(preds, refs, iids)
        tp, fp, fn = pooled(c, iids)
        p, r, f1 = prf(tp, fp, fn)
        print(json.dumps({"arm": "J_Q_1024", "model": args.model, "n": len(iids), "tp": tp, "fp": fp, "fn": fn, "p": round(p, 4), "r": round(r, 4), "f1": round(f1, 4)}, indent=2))


if __name__ == "__main__":
    main()
