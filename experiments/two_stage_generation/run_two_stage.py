#!/usr/bin/env python3
"""Mode B runner for UTC417 Two-Stage Generation (T_Q_512_512, Table 3).

Stage 1 selects competency IDs (num_predict=512).
Stage 2 extracts exact verbatim evidence strictly for the frozen Stage-1 IDs (num_predict=512).
Supports resuming from JSONL checkpoints and evaluating additional LLMs via --model / --backend.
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
from joint_and_twostage import SYSTEM, s1_prompt, s2_prompt  # noqa: E402
from metrics import per_item_counts, pooled, prf  # noqa: E402


def _extract_json(content: str | None) -> dict[str, Any] | None:
    if not content:
        return None
    s = content.strip()
    if s.startswith("```"):
        s = "\n".join(line for line in s.splitlines() if not line.strip().startswith("```"))
    try:
        return json.loads(s[s.find("{") : s.rfind("}") + 1])
    except Exception:  # noqa: BLE001
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Run UTC417 Two-Stage Generation (T_Q_512_512).")
    parser.add_argument("--data-dir", type=Path, required=True, help="Directory with ITEMS.jsonl, ONTOLOGY.json, REFERENCES.scoring_only.json")
    parser.add_argument("--out", type=Path, required=True, help="Output JSONL checkpoint file.")
    parser.add_argument("--backend", choices=["ollama", "openai_compatible"], default="ollama")
    parser.add_argument("--host", type=str, default=None)
    parser.add_argument("--model", type=str, default="qwen3.5:4b")
    parser.add_argument("--num-predict-s1", type=int, default=512)
    parser.add_argument("--num-predict-s2", type=int, default=512)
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
        ck = f"T_Q_512_512|{iid}"
        if ck in done:
            continue
        text = it.get("source_text") or it.get("text") or ""
        cands = list(it.get("ordered_candidate_ids") or it["candidates"])
        cand_set = set(cands)

        r1 = client.chat(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": s1_prompt(text, cands, ont)}],
            temperature=0.0,
            seed=args.seed,
            num_predict=args.num_predict_s1,
            think=False,
        )
        obj1 = _extract_json(r1["content"]) if r1["status"] == "SUCCEEDED" else None
        frozen = list(dict.fromkeys(str(x).strip() for x in ((obj1 or {}).get("selected_ids") or []) if str(x).strip() in cand_set))

        ev_map: dict[str, list[str]] = {}
        s2_status = "SKIPPED_EMPTY"
        s2_elapsed = 0.0
        if frozen:
            r2 = client.chat(
                [{"role": "system", "content": SYSTEM}, {"role": "user", "content": s2_prompt(text, frozen, ont)}],
                temperature=0.0,
                seed=args.seed,
                num_predict=args.num_predict_s2,
                think=False,
            )
            s2_elapsed = r2["elapsed_s"]
            obj2 = _extract_json(r2["content"]) if r2["status"] == "SUCCEEDED" else None
            s2_status = "VALID" if obj2 is not None else r2["status"]
            for row in (obj2 or {}).get("evidence") or []:
                if isinstance(row, dict):
                    cid = str(row.get("id") or "").strip()
                    if cid in frozen:
                        quotes = [str(q) for q in (row.get("quotes") or []) if isinstance(q, str) and q.strip()]
                        ev_map[cid] = [q for q in quotes if q in text]

        accepted = [cid for cid in frozen if ev_map.get(cid)]
        rec = {
            "checkpoint_key": ck,
            "arm": "T_Q_512_512",
            "model": args.model,
            "item_id": iid,
            "group_id": it.get("group_id"),
            "s1_status": "VALID" if obj1 is not None else r1["status"],
            "s2_status": s2_status,
            "selected_ids": frozen,
            "accepted_ids": accepted,
            "evidence": {cid: ev_map.get(cid, []) for cid in frozen},
            "elapsed_s_s1": r1["elapsed_s"],
            "elapsed_s_s2": s2_elapsed,
        }
        append_checkpoint(args.out, rec)
        done[ck] = rec

    refs_path = args.data_dir / "REFERENCES.scoring_only.json"
    if refs_path.exists():
        refs = {k: set(v) for k, v in json.loads(refs_path.read_text(encoding="utf-8")).items()}
        iids = [it["item_id"] for it in items]
        preds = {iid: done[f"T_Q_512_512|{iid}"]["accepted_ids"] for iid in iids}
        c = per_item_counts(preds, refs, iids)
        tp, fp, fn = pooled(c, iids)
        p, r, f1 = prf(tp, fp, fn)
        print(json.dumps({"arm": "T_Q_512_512", "model": args.model, "n": len(iids), "tp": tp, "fp": fp, "fn": fn, "p": round(p, 4), "r": round(r, 4), "f1": round(f1, 4)}, indent=2))


if __name__ == "__main__":
    main()
