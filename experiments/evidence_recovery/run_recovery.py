#!/usr/bin/env python3
"""Mode A & Mode B runner/evaluator for P6 Fixed-Authorization Targeted Evidence Recovery.

Cohort: 76 deduplicated UTC fragments (38 Stratum A with >=1 missing E0 evidence; 38 Stratum B
with complete E0 evidence), 101 frozen S1 competency links.

Arms:
  E0   Frozen initial evidence state (60/101 evidenced, 41 missing)
  J    Joint one-pass regeneration over H1 top-5 candidates (selection free)
  J_L  Deterministic lock applied offline to J's output (accepted IDs intersected with S1)
  T    Full locked extract-only regeneration for all S1 IDs
  R    Targeted locked refresh (retains valid E0; refreshes only missing IDs on Stratum A)
  DL   Deterministic token-overlap lookup baseline (no LLM call)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "experiments"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "prompts"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "evaluation"))

from common_llm import PortableLLMClient, append_checkpoint, load_checkpoint  # noqa: E402
from evidence_recovery_prompts import (  # noqa: E402
    build_e2_extract_only_prompt,
    build_one_pass_prompt,
    normalize_selected_objects,
)
from metrics import counts, paired_bootstrap, prf  # noqa: E402
from moodle_competency.gemini_alignment import build_request_prompt  # noqa: E402
from moodle_competency.ollama_alignment import build_response_schema, extract_json_object  # noqa: E402
from moodle_competency.research_evidence_policies import apply_policy  # noqa: E402


def validate_p6_response(content: str | None, text: str, allow: list[str]) -> tuple[list[str], list[str], dict[str, list[str]], str]:
    """Exact P6 validator: normalize_selected_objects + apply_policy('V2_ANCHORED')."""
    if content is None:
        return [], [], {}, "TRANSPORT_FAILURE"
    try:
        parsed = extract_json_object(content)
    except Exception:  # noqa: BLE001
        return [], [], {}, "INVALID_JSON"
    raw: list[str] = []
    for s in parsed.get("selected") or []:
        if isinstance(s, dict):
            cid = str(s.get("idnumber") or s.get("competency_id") or s.get("id") or "").strip()
            if cid and str(s.get("status") or "").upper() not in {"NOT_FOUND", "MISSING", "ABSENT"}:
                raw.append(cid)
        elif isinstance(s, str):
            raw.append(s.strip())
    sel = normalize_selected_objects(parsed, list(allow))
    res = apply_policy(
        selected=[{k: v for k, v in s.items() if not k.startswith("_")} for s in sel],
        fragment_text=text,
        policy="V2_ANCHORED",
        response_valid=True,
        allowed_candidates=list(allow),
    )
    acc = sorted(res["accepted_ids"])
    ev = {s["idnumber"]: [q for q in s.get("evidence") or [] if q in text] for s in sel if s["idnumber"] in acc}
    return sorted(set(raw)), acc, ev, "OK"


def dl_lookup(text: str, cid: str, meta: dict[str, dict[str, Any]]) -> str | None:
    sents = [m for m in re.finditer(r"[^.!?\n]+[.!?]?", text) if m.group().strip()]
    m_cid = meta.get(cid) or {}
    words = set(re.findall(r"\w{4,}", (str(m_cid.get("label", "")) + " " + str(m_cid.get("description", ""))).lower()))
    best = max(sents, key=lambda m: (len(words & set(re.findall(r"\w{4,}", m.group().lower()))), -m.start()), default=None)
    if best is None or not (words & set(re.findall(r"\w{4,}", best.group().lower()))):
        return None
    return best.group().strip()


def evaluate_p6(cohort_path: Path, responses_path: Path, meta_path: Path) -> dict[str, Any]:
    """Recompute the exact P6 metrics & 20,000-draw paired course bootstrap from responses JSONL."""
    cohort = [json.loads(l) for l in cohort_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    resp_map: dict[tuple[str, str], dict[str, Any]] = {}
    for line in responses_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        resp_map[(r["arm"], r["item_id"])] = r

    arms: dict[str, dict[str, set[str]]] = {k: {} for k in ("E0", "J_RAW", "J", "J_L", "T", "R", "DL")}
    ev_ok: dict[str, dict[str, set[str]]] = {k: {} for k in arms}
    status = Counter()
    cost = Counter()
    raw_outside = 0
    raw_outside_frag = 0
    jaccard_raw: list[float] = []
    jaccard_acc: list[float] = []

    def _jaccard(a: set[str], b: set[str]) -> float:
        return len(a & b) / len(a | b) if (a | b) else 1.0

    for row in cohort:
        fid = row["fragment_id"]
        text = row["fragment_text"]
        S = set(row["stage1_ids"])
        cands = list(row["candidate_ids"])
        e0 = set(row["e0_accepted_ids"]) & S
        arms["E0"][fid] = e0
        ev_ok["E0"][fid] = e0

        rj = resp_map.get(("J", fid))
        raw, accj, _, stj = validate_p6_response(rj["content"] if rj and rj["status"] == "SUCCEEDED" else None, text, cands)
        status[f"J:{stj if rj and rj['status'] == 'SUCCEEDED' else 'TRANSPORT'}"] += 1
        out_raw = set(raw) - S
        raw_outside += len(out_raw)
        raw_outside_frag += int(bool(out_raw))
        arms["J_RAW"][fid] = set(raw)
        arms["J"][fid] = set(accj)
        arms["J_L"][fid] = set(accj) & S
        ev_ok["J"][fid] = set(accj) & S
        ev_ok["J_L"][fid] = set(accj) & S
        jaccard_raw.append(_jaccard(set(raw) & set(cands), S))
        jaccard_acc.append(_jaccard(set(accj), S))

        rt = resp_map.get(("T", fid))
        _, acct, _, stt = validate_p6_response(rt["content"] if rt and rt["status"] == "SUCCEEDED" else None, text, sorted(S))
        status[f"T:{stt if rt and rt['status'] == 'SUCCEEDED' else 'TRANSPORT'}"] += 1
        arms["T"][fid] = set(acct) & S
        ev_ok["T"][fid] = set(acct) & S

        missing = sorted(S - e0)
        if missing:
            rr = resp_map.get(("R", fid))
            _, accr, _, str_ = validate_p6_response(rr["content"] if rr and rr["status"] == "SUCCEEDED" else None, text, missing)
            status[f"R:{str_ if rr and rr['status'] == 'SUCCEEDED' else 'TRANSPORT'}"] += 1
            arms["R"][fid] = e0 | (set(accr) & set(missing))
        else:
            arms["R"][fid] = set(e0)
        ev_ok["R"][fid] = arms["R"][fid]

        dl = {c for c in missing if dl_lookup(text, c, meta)}
        arms["DL"][fid] = e0 | dl
        ev_ok["DL"][fid] = arms["DL"][fid]

        for arm in ("J", "T", "R"):
            r = resp_map.get((arm, fid))
            if r:
                cost[f"{arm}_calls"] += 1
                cost[f"{arm}_tokens"] += (r.get("prompt_tokens") or 0) + (r.get("output_tokens") or 0)

    items = [r["fragment_id"] for r in cohort]
    clusters = {fid: fid.split(":")[0] for fid in items}
    G = {r["fragment_id"]: set(r.get("gold_ids") or []) for r in cohort}
    S_all = {r["fragment_id"]: set(r["stage1_ids"]) for r in cohort}

    res: dict[str, Any] = {
        "n_fragments": len(items),
        "S1_ids_total": sum(len(S_all[f]) for f in items),
        "E0_missing_ids_total": sum(len(S_all[f] - arms["E0"][f]) for f in items),
        "response_status": dict(status),
        "J_raw_outside_S1_ids": raw_outside,
        "J_fragments_with_outside_attempts": raw_outside_frag,
        "J_mean_jaccard_raw_vs_S1": round(sum(jaccard_raw) / len(items), 4),
        "J_mean_jaccard_accepted_vs_S1": round(sum(jaccard_acc) / len(items), 4),
        "accepted_outside_S1_additions": {
            "J": sum(len(arms["J"][f] - S_all[f]) for f in items),
            "J_L": 0,
            "T": 0,
            "R": 0,
            "DL": 0,
        },
        "cost": dict(cost),
    }
    for k in ("E0", "J_L", "T", "R", "DL"):
        res[f"{k}_S1_ids_with_accepted_evidence"] = sum(len(ev_ok[k][f]) for f in items)
        res[f"{k}_retained_E0_valid"] = sum(len(ev_ok[k][f] & arms["E0"][f]) for f in items)
        res[f"{k}_lost_E0_valid"] = sum(len(arms["E0"][f] - ev_ok[k][f]) for f in items)
        res[f"{k}_recovered_E0_missing"] = sum(len((ev_ok[k][f] - arms["E0"][f]) & S_all[f]) for f in items)

    cnt = {}
    for k in ("E0", "J", "J_L", "T", "R", "DL"):
        cnt[k] = {f: counts(arms[k][f], G[f]) for f in items}
        tp, fp, fn = (sum(c[i] for c in cnt[k].values()) for i in range(3))
        P, Rc, F = prf(tp, fp, fn)
        res[f"assoc_{k}"] = {"tp": tp, "fp": fp, "fn": fn, "p": round(P, 4), "r": round(Rc, 4), "f1": round(F, 4)}
    for a, b in (("J_L", "T"), ("R", "T"), ("R", "J_L"), ("J", "J_L"), ("T", "E0"), ("R", "E0"), ("DL", "E0")):
        d, lo, hi, _ = paired_bootstrap(cnt[a], cnt[b], clusters, draws=20000, seed=20261213)
        res[f"f1_diff_{a}_minus_{b}"] = [round(d, 4), round(lo, 4), round(hi, 4)]
    return res


def run_p6_inference(
    cohort_path: Path,
    meta_path: Path,
    out_responses: Path,
    *,
    backend: str,
    host: str | None,
    model: str,
    limit: int = 0,
) -> None:
    cohort = [json.loads(l) for l in cohort_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if limit > 0:
        cohort = cohort[:limit]
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    done = load_checkpoint(out_responses)
    client = PortableLLMClient(backend=backend, model=model, host=host)

    for row in cohort:
        fid = row["fragment_id"]
        text = row["fragment_text"]
        title = str(row.get("title") or "")
        S = list(row["stage1_ids"])
        cands = list(row["candidate_ids"])
        e0 = set(row["e0_accepted_ids"]) & set(S)
        missing = [c for c in S if c not in e0]

        j_cands = [{**dict(meta[c]), "rank": k} for k, c in enumerate(cands, 1)]
        t_cands = [{**dict(meta[c]), "rank": k} for k, c in enumerate(S, 1)]
        plans: list[tuple[str, dict[str, Any]]] = [
            (
                "J",
                {
                    "fragment_id": fid,
                    "fragment_text": text,
                    "title": title,
                    "candidates": j_cands,
                    "allowed_idnumbers": cands,
                    "prompt": build_one_pass_prompt(
                        fragment_id=fid,
                        fragment_text=text,
                        title=title,
                        candidates=j_cands,
                        instruction_mode="hierarchy",
                        two_stage_selection_only=False,
                    ),
                },
            ),
            (
                "T",
                {
                    "fragment_id": fid,
                    "fragment_text": text,
                    "title": title,
                    "candidates": t_cands,
                    "allowed_idnumbers": S,
                    "research_extract_only": True,
                    "prompt": build_e2_extract_only_prompt(
                        fragment_id=fid,
                        fragment_text=text,
                        title=title,
                        selected_ids=S,
                        meta_by_id=meta,
                    ),
                },
            ),
        ]
        if missing:
            r_cands = [{**dict(meta[c]), "rank": k} for k, c in enumerate(missing, 1)]
            plans.append(
                (
                    "R",
                    {
                        "fragment_id": fid,
                        "fragment_text": text,
                        "title": title,
                        "candidates": r_cands,
                        "allowed_idnumbers": missing,
                        "research_extract_only": True,
                        "prompt": build_e2_extract_only_prompt(
                            fragment_id=fid,
                            fragment_text=text,
                            title=title,
                            selected_ids=missing,
                            meta_by_id=meta,
                        ),
                    },
                )
            )
        for arm, task in plans:
            ck = f"{arm}|{fid}"
            if ck in done:
                continue
            resp = client.chat(
                [{"role": "user", "content": build_request_prompt(task)}],
                schema=build_response_schema(task),
                temperature=0.0,
                num_predict=2048,
                think=False,
                keep_alive="30m",
            )
            rec = {
                "checkpoint_key": ck,
                "arm": arm,
                "item_id": fid,
                "model": model,
                **resp,
            }
            append_checkpoint(out_responses, rec)
            done[ck] = rec


def main() -> None:
    parser = argparse.ArgumentParser(description="P6 Fixed-Authorization Evidence Recovery (Mode A evaluation & Mode B runner).")
    parser.add_argument("--data-dir", type=Path, required=True, help="Directory with p6_cohort_76.jsonl, p6_meta.json, and p6_archived_responses.jsonl")
    parser.add_argument("--mode", choices=["archived", "full"], default="archived")
    parser.add_argument("--out", type=Path, default=None, help="Output JSONL for Mode B responses.")
    parser.add_argument("--backend", choices=["ollama", "openai_compatible"], default="ollama")
    parser.add_argument("--host", type=str, default=None)
    parser.add_argument("--model", type=str, default="qwen3.5:4b")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    cohort_path = args.data_dir / "p6_cohort_76.jsonl"
    meta_path = args.data_dir / "p6_meta.json"
    if args.mode == "archived":
        res = evaluate_p6(cohort_path, args.data_dir / "p6_archived_responses.jsonl", meta_path)
    else:
        if args.out is None:
            raise SystemExit("--out is required for --mode full")
        run_p6_inference(cohort_path, meta_path, args.out, backend=args.backend, host=args.host, model=args.model, limit=args.limit)
        res = evaluate_p6(cohort_path, args.out, meta_path)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
