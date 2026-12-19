#!/usr/bin/env python3
"""Mode A & Mode B runner for External OATutor Panels (Dec 13 Report Sec. 3 & continuation panels).

Supports all three December 13 OATutor panels (CC BY 4.0, OATutor-Content commit 5693acd):
  - college_algebra    (125 steps, 54 lesson clusters, seed 20261212)
  - elementary_algebra (200 steps, 71 lesson clusters, seed 20261213)
  - intro_statistics   (150 steps, 59 lesson clusters, seed 20261213)

Mode A (--mode archived):
  Recomputes exact TP/FP/FN/P/R/Micro-F1 and 20,000-draw paired cluster bootstrap CIs from the
  archived predictions without running LLM inference.

Mode B (--mode full):
  1. Computes the 7 full-catalogue rankings via moodle_competency.f2_rankers.RankerSuite
     (portable HuggingFace E5-base + BGE-M3 CLS encoders, or pinned local snapshots via AARECO_MODELS_ROOT).
  2. Computes all 5 original top-1 retrieval baselines under the exact matched evaluation protocol:
     B0_BM25_TOP1, B0_TFIDF_TOP1, B1_E5_TOP1, B2_BGE_TOP1, B3_RRF_BGE_TOP1.
  3. Runs B4 (LBG-BM25 top-5 + LLM) and B5 (BGE-M3 top-5 + LLM) using the verbatim OATutor quote
     prompt with --model (default qwen3.5:4b, or any Ollama / OpenAI-compatible LLM), with locked
     run-configuration checkpoint isolation, transport circuit breaker, and full raw/token/timing logs.
  4. Applies the frozen UTC417 F2 model (AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json, threshold 0.40)
     strictly offline with zero retraining to produce B6 (BGE-M3 + LLM + F2).
  5. Evaluates all top-1 retrieval baselines alongside B4, B5, and B6 with 20,000-draw paired
     cluster bootstrap CIs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "experiments"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "prompts"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "evaluation"))

from common_llm import (  # noqa: E402
    LLMClient,
    LockedCheckpointStore,
    RunLockConfig,
    sha256_file,
    sha256_text,
)
from metrics import paired_bootstrap, per_item_counts, pooled, prf  # noqa: E402
from moodle_competency.f2_rank_features import (  # noqa: E402
    RANKERS,
    CompetencyRanking,
    FrozenF2,
    feature_row,
)
from moodle_competency.f2_rankers import (  # noqa: E402
    BGE_REVISION,
    E5_REVISION,
    DenseEncoders,
    RankerSuite,
    local_dense_encoders,
)
from oatutor_prompts import SYSTEM_QUOTE, build_oatutor_messages, decode_quote_response  # noqa: E402

EXPECTED_ARTIFACT_SHA256 = "cd1f946595ecbf50352c7dd0dc8ded9350daf92f0e2c909356d39b538cfb8edf"
DEFAULT_ARTIFACT = REPO_ROOT / "artifacts" / "f2" / "AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json"

PANEL_DEFAULTS = {
    "college_algebra": {"seed": 20261212, "dir": REPO_ROOT / "data" / "splits" / "oatutor_college_algebra"},
    "elementary_algebra": {"seed": 20261213, "dir": REPO_ROOT / "data" / "splits" / "oatutor_elementary_algebra"},
    "intro_statistics": {"seed": 20261213, "dir": REPO_ROOT / "data" / "splits" / "oatutor_intro_statistics"},
}

TOP1_BASELINES: tuple[tuple[str, str], ...] = (
    ("B0_BM25_TOP1", "bm25"),
    ("B0_TFIDF_TOP1", "tfidf"),
    ("B1_E5_TOP1", "e5"),
    ("B2_BGE_TOP1", "bge"),
    ("B3_RRF_BGE_TOP1", "rrf_bge"),
)


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def compute_top1_baselines(
    rankings_by_item: dict[str, dict[str, CompetencyRanking]],
    item_ids: list[str],
) -> dict[str, dict[str, list[str]]]:
    """Extract the 5 original top-1 retrieval baselines on the exact matched item population."""
    out: dict[str, dict[str, list[str]]] = {}
    for arm_name, rk_key in TOP1_BASELINES:
        out[arm_name] = {
            iid: list(rankings_by_item[iid][rk_key].ranked_ids[:1]) for iid in item_ids if iid in rankings_by_item
        }
    return out


def portable_dense_encoders(*, device: str = "cuda", models_root: Path | None = None) -> DenseEncoders:
    """Load E5-base and BGE-M3 from local pinned snapshots (if AARECO_MODELS_ROOT is set) or HuggingFace Hub."""
    if models_root is not None and (models_root / "aareco_p123_upstream_cache" / "bge").exists():
        return local_dense_encoders(models_root, device=device)

    e5_id = os.getenv("AARECO_E5_MODEL", "intfloat/multilingual-e5-base")
    bge_id = os.getenv("AARECO_BGE_M3_MODEL", "BAAI/bge-m3")
    e5_rev = os.getenv("AARECO_E5_REVISION", E5_REVISION)
    bge_rev = os.getenv("AARECO_BGE_REVISION", BGE_REVISION)
    cache: dict[str, Any] = {}

    def e5(prefix: str):
        def encode(texts):
            import torch
            from sentence_transformers import SentenceTransformer

            if "e5" not in cache:
                m = SentenceTransformer(
                    e5_id,
                    revision=e5_rev if "/" in e5_id and not Path(e5_id).exists() else None,
                    device=device,
                    trust_remote_code=False,
                    model_kwargs={"torch_dtype": torch.float32},
                )
                m.max_seq_length = 512
                cache["e5"] = m
            raw = cache["e5"].encode(
                [prefix + t for t in texts],
                batch_size=8,
                normalize_embeddings=True,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
            return np.asarray(raw, dtype=np.float32)

        return encode

    def bge(texts):
        import torch
        from transformers import AutoModel, AutoTokenizer

        if "bge" not in cache:
            kw = {"revision": bge_rev} if ("/" in bge_id and not Path(bge_id).exists()) else {}
            cache["bge_tok"] = AutoTokenizer.from_pretrained(bge_id, trust_remote_code=False, **kw)
            cache["bge"] = AutoModel.from_pretrained(
                bge_id, trust_remote_code=False, torch_dtype=torch.float32, **kw
            ).to(device).eval()
        tok, model, out = cache["bge_tok"], cache["bge"], []
        with torch.inference_mode():
            for start in range(0, len(texts), 8):
                batch = tok(
                    list(texts[start : start + 8]),
                    return_tensors="pt",
                    padding=True,
                    truncation=True,
                    max_length=512,
                ).to(device)
                vec = torch.nn.functional.normalize(model(**batch).last_hidden_state[:, 0], p=2, dim=-1)
                out.append(vec.cpu().numpy())
        return np.asarray(np.concatenate(out), dtype=np.float32)

    return DenseEncoders(e5("query: "), e5("passage: "), bge)


def evaluate_archived_panel(panel_name: str, panel_dir: Path | None = None) -> dict[str, Any]:
    cfg = PANEL_DEFAULTS[panel_name]
    pdir = panel_dir or cfg["dir"]
    seed = cfg["seed"]
    items = _load_jsonl(pdir / "items.jsonl")
    ref_rows = _load_jsonl(pdir / "refs.jsonl")
    refs = {r["item_id"]: set(r.get("reference_ids_in_catalogue") or r["reference_ids"]) for r in ref_rows}
    iids = [r["item_id"] for r in items]
    clusters = {r["item_id"]: r["cluster_id"] for r in ref_rows}

    preds: dict[str, dict[str, list[str]]] = {}
    if panel_name == "college_algebra":
        by_arm: dict[str, dict[str, list[str]]] = {}
        for r in _load_jsonl(pdir / "archived_predictions.jsonl"):
            props = r.get("proposals") or r.get("strict") or []
            by_arm.setdefault(r["arm"], {})[r["item_id"]] = [p["competency_id"] for p in props]
        preds["B4_LBG_BM25_LLM"] = by_arm["B4_LBG_BM25"]
        preds["B5_BGEM3_LLM"] = by_arm["B5_BGE_CLS"]
        preds["B6_BGEM3_LLM_F2"] = {
            r["item_id"]: list(r.get("selected_ids") or r.get("f2_kept_ids") or [])
            for r in _load_jsonl(pdir / "archived_b6_f2.jsonl")
        }
    else:
        preds["B4_LBG_BM25_LLM"] = {
            r["item_id"]: [p["competency_id"] for p in (r.get("strict") or [])]
            for r in _load_jsonl(pdir / "archived_predictions_b4.jsonl")
        }
        preds["B5_BGEM3_LLM"] = {
            r["item_id"]: [p["competency_id"] for p in (r.get("strict") or [])]
            for r in _load_jsonl(pdir / "archived_predictions_b5.jsonl")
        }
        preds["B6_BGEM3_LLM_F2"] = {
            r["item_id"]: list(r.get("selected_ids") or r.get("f2_kept_ids") or [])
            for r in _load_jsonl(pdir / "archived_f2_b5_strict.jsonl")
        }
        top1_path = pdir / "archived_top1.jsonl"
        if top1_path.exists():
            by_r: dict[str, dict[str, list[str]]] = {}
            for r in _load_jsonl(top1_path):
                iid = r["item_id"]
                for k, v in r.items():
                    if k != "item_id" and isinstance(v, list):
                        by_r.setdefault(k, {})[iid] = list(v)
            for rk, mp in by_r.items():
                preds[rk] = mp

    arm_metrics: dict[str, Any] = {}
    counts_by_arm: dict[str, dict[str, tuple[int, int, int]]] = {}
    for name, mp in preds.items():
        c = per_item_counts(mp, refs, iids)
        counts_by_arm[name] = c
        tp, fp, fn = pooled(c, iids)
        p, r, f1 = prf(tp, fp, fn)
        arm_metrics[name] = {"tp": tp, "fp": fp, "fn": fn, "p": round(p, 4), "r": round(r, 4), "f1": round(f1, 4)}

    diff, lo, hi, p_gt0 = paired_bootstrap(
        counts_by_arm["B6_BGEM3_LLM_F2"],
        counts_by_arm["B5_BGEM3_LLM"],
        clusters,
        draws=20000,
        seed=seed,
    )
    return {
        "panel": panel_name,
        "n_items": len(iids),
        "n_clusters": len(set(clusters.values())),
        "seed": seed,
        "arms": arm_metrics,
        "B6_minus_B5": {"delta_f1": round(diff, 4), "ci95": [round(lo, 4), round(hi, 4)], "p_gt0": round(p_gt0, 4)},
    }


def _load_archived_rankings(path: Path, catalogue_ids: list[str]) -> dict[str, dict[str, CompetencyRanking]]:
    out: dict[str, dict[str, CompetencyRanking]] = {}
    for row in _load_jsonl(path):
        iid = row["item_id"]
        if "rankings" in row:
            out[iid] = {
                rk: CompetencyRanking(row["rankings"][rk]["order"], row["rankings"][rk]["scores"], catalogue_ids)
                for rk in RANKERS
            }
        elif "top20" in row and "top20_scores" in row:
            per_rk: dict[str, CompetencyRanking] = {}
            for rk in RANKERS:
                top_ids = list(row["top20"][rk])
                top_scores = [float(s) for s in row["top20_scores"][rk]]
                scores_map: dict[str, float] = dict(zip(top_ids, top_scores))
                floor = (min(top_scores) if top_scores else 0.0) - 1e-6
                tail = [cid for cid in catalogue_ids if cid not in scores_map]
                for cid in tail:
                    scores_map[cid] = floor
                per_rk[rk] = CompetencyRanking(top_ids + tail, scores_map, catalogue_ids)
            out[iid] = per_rk
        else:
            raise KeyError(f"Unrecognized archived ranking format in {path}: keys={list(row.keys())}")
    return out


def run_full_panel(
    panel_name: str,
    *,
    panel_dir: Path | None,
    out_dir: Path,
    backend: str,
    host: str | None,
    model: str,
    artifact_path: Path,
    device: str = "cuda",
    limit: int = 0,
    reuse_archived_rankings: bool = False,
    max_consecutive_transport_failures: int = 5,
) -> dict[str, Any]:
    cfg = PANEL_DEFAULTS[panel_name]
    pdir = panel_dir or cfg["dir"]
    seed = cfg["seed"]
    out_dir.mkdir(parents=True, exist_ok=True)

    items = _load_jsonl(pdir / "items.jsonl")
    if limit > 0:
        items = items[:limit]
    catalogue_list = _load_jsonl(pdir / "catalogue.jsonl")
    catalogue = {c["competency_id"]: c for c in catalogue_list}
    catalogue_ids = sorted(catalogue)
    defs = {cid: c.get("definition") or c.get("description") or c.get("label") or cid for cid, c in catalogue.items()}
    ref_rows = _load_jsonl(pdir / "refs.jsonl")
    refs = {r["item_id"]: set(r.get("reference_ids_in_catalogue") or r["reference_ids"]) for r in ref_rows}
    iids = [r["item_id"] for r in items]
    clusters = {r["item_id"]: r["cluster_id"] for r in ref_rows}

    # Step 1: 7-ranker retrieval
    arch_rk_path = pdir / "archived_rankings.jsonl"
    if reuse_archived_rankings and arch_rk_path.exists():
        rankings_by_item = _load_archived_rankings(arch_rk_path, catalogue_ids)
        retrieval_source = "archived_rankings"
    else:
        models_root = Path(os.environ["AARECO_MODELS_ROOT"]) if os.getenv("AARECO_MODELS_ROOT") else None
        encoders = portable_dense_encoders(device=device, models_root=models_root)
        suite = RankerSuite(catalogue, encoders)
        rankings_by_item, _ = suite.rank({it["item_id"]: it["text"] for it in items})
        retrieval_source = "fresh_7_ranker_suite"

    # Step 1b: Original top-1 retrieval baselines on exact matched items
    top1_preds = compute_top1_baselines(rankings_by_item, iids)
    top1_rows = [
        {"item_id": iid, **{arm: top1_preds[arm][iid] for arm, _ in TOP1_BASELINES}}
        for iid in iids
    ]
    (out_dir / f"{panel_name}_top1_predictions.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in top1_rows) + "\n",
        encoding="utf-8",
    )

    # Step 2: B4 (LBG-BM25 top-5) and B5 (BGE-M3 top-5) LLM inference with locked checkpointing
    effective_backend = "openai" if backend == "openai_compatible" else backend
    client = LLMClient(
        backend=effective_backend,
        model=model,
        host=host or os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
        max_consecutive_transport_failures=max_consecutive_transport_failures,
    )
    lock_cfg = RunLockConfig(
        experiment=f"oatutor_{panel_name}_full",
        backend=effective_backend,
        model=model,
        model_digest=client.model_digest,
        prompt_hashes={"system_quote": sha256_text(SYSTEM_QUOTE), "kind": sha256_text("oatutor_quote_v1")},
        dataset_id=f"oatutor_{panel_name}",
        dataset_sha256=sha256_file(pdir / "items.jsonl") + ":" + sha256_file(pdir / "catalogue.jsonl"),
        retrieval_config={
            "source": retrieval_source,
            "b4_ranker": "lbg_bm25",
            "b5_ranker": "bge",
            "top_k": 5,
            "f2_artifact_sha256": EXPECTED_ARTIFACT_SHA256,
        },
        generation_params={
            "temperature": 0.0,
            "seed": 17,
            "num_ctx": 8192,
            "num_predict": 600,
            "think": False,
            "response_format": "schema",
        },
    )
    store = LockedCheckpointStore(
        out_dir / f"{panel_name}_llm_predictions.jsonl", lock_cfg, key_field="checkpoint_key"
    )
    done = store.load_completed()

    for arm, rk_key in (("B4", "lbg_bm25"), ("B5", "bge")):
        for it in items:
            iid = it["item_id"]
            ck = f"{arm}|{iid}"
            if ck in done:
                continue
            cands = list(rankings_by_item[iid][rk_key].ranked_ids[:5])
            msgs, schema, _ = build_oatutor_messages(it["text"], cands, defs, kind="quote")
            sys_msg = msgs[0]["content"]
            usr_msg = msgs[1]["content"]
            resp = client.chat(
                system_prompt=sys_msg,
                user_prompt=usr_msg,
                temperature=0.0,
                seed=17,
                num_ctx=8192,
                num_predict=600,
                think=False,
                response_format=schema if effective_backend == "ollama" else "json",
            )
            strict, partial, bad = (None, [], {"transport": 1})
            if resp.status == "OK" and resp.content:
                try:
                    strict, partial, bad = decode_quote_response(resp.content, it["text"], cands)
                except Exception:  # noqa: BLE001
                    strict, partial, bad = None, [], {"schema": 1}
            rec = {
                "checkpoint_key": ck,
                "arm": arm,
                "model": model,
                "item_id": iid,
                "candidates": cands,
                "status": resp.status,
                "strict": strict,
                "partial": partial,
                "bad": bad,
                "prompt_sha256": sha256_text(usr_msg),
                "telemetry": resp.to_telemetry_dict(),
            }
            store.append(rec)
            done[ck] = rec

    # Step 3: B6 offline F2 filtering on B5 strict proposals using frozen UTC417 artifact
    frozen = FrozenF2.load(artifact_path, EXPECTED_ARTIFACT_SHA256)
    b4_preds = {iid: [p["competency_id"] for p in (done[f"B4|{iid}"].get("strict") or [])] for iid in iids}
    b5_preds = {iid: [p["competency_id"] for p in (done[f"B5|{iid}"].get("strict") or [])] for iid in iids}
    b6_preds: dict[str, list[str]] = {}
    for it in items:
        iid = it["item_id"]
        cids = b5_preds[iid]
        if not cids:
            b6_preds[iid] = []
            continue
        matrix = [feature_row(it["text"], cid, catalogue[cid], rankings_by_item[iid]) for cid in cids]
        probs = frozen.probabilities(matrix)
        b6_preds[iid] = [cid for cid, prob in zip(cids, probs) if float(prob) >= frozen.threshold]

    # Step 4: Score ALL top-1 retrieval baselines + B4 + B5 + B6 under the exact matched protocol
    all_arms: list[tuple[str, dict[str, list[str]]]] = [
        (arm_name, top1_preds[arm_name]) for arm_name, _ in TOP1_BASELINES
    ] + [
        ("B4_LBG_BM25_LLM", b4_preds),
        ("B5_BGEM3_LLM", b5_preds),
        ("B6_BGEM3_LLM_F2", b6_preds),
    ]
    counts_map: dict[str, dict[str, tuple[int, int, int]]] = {}
    summary: dict[str, Any] = {
        "panel": panel_name,
        "model": model,
        "model_digest": client.model_digest,
        "n_items": len(iids),
        "n_clusters": len({clusters[iid] for iid in iids}),
        "retrieval_source": retrieval_source,
        "arms": {},
        "run_lock": lock_cfg.to_dict(),
    }
    for label, mp in all_arms:
        c = per_item_counts(mp, refs, iids)
        counts_map[label] = c
        tp, fp, fn = pooled(c, iids)
        p, r, f1 = prf(tp, fp, fn)
        summary["arms"][label] = {"tp": tp, "fp": fp, "fn": fn, "p": round(p, 4), "r": round(r, 4), "f1": round(f1, 4)}

    subset_clusters = {iid: clusters[iid] for iid in iids}
    diff, lo, hi, p_gt0 = paired_bootstrap(
        counts_map["B6_BGEM3_LLM_F2"],
        counts_map["B5_BGEM3_LLM"],
        subset_clusters,
        draws=20000,
        seed=seed,
    )
    summary["B6_minus_B5"] = {"delta_f1": round(diff, 4), "ci95": [round(lo, 4), round(hi, 4)], "p_gt0": round(p_gt0, 4)}
    (out_dir / f"{panel_name}_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="OATutor External Validation Panel Runner (Mode A & Mode B).")
    parser.add_argument("--panel", choices=list(PANEL_DEFAULTS), required=True)
    parser.add_argument("--mode", choices=["archived", "full"], default="archived")
    parser.add_argument("--panel-dir", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=Path("results/oatutor_fresh"))
    parser.add_argument("--backend", choices=["ollama", "openai", "openai_compatible"], default="ollama")
    parser.add_argument("--host", type=str, default=None)
    parser.add_argument("--model", type=str, default="qwen3.5:4b")
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--device", type=str, default=os.getenv("AARECO_DEVICE", "cuda"))
    parser.add_argument("--limit", type=int, default=0, help="Optional item cap for smoke tests.")
    parser.add_argument("--max-consecutive-transport-failures", type=int, default=5)
    parser.add_argument(
        "--reuse-archived-rankings",
        action="store_true",
        help="Reuse archived 7-ranker outputs when present instead of recomputing dense embeddings.",
    )
    args = parser.parse_args()

    if args.mode == "archived":
        res = evaluate_archived_panel(args.panel, args.panel_dir)
    else:
        res = run_full_panel(
            args.panel,
            panel_dir=args.panel_dir,
            out_dir=args.out_dir,
            backend=args.backend,
            host=args.host,
            model=args.model,
            artifact_path=args.artifact,
            device=args.device,
            limit=args.limit,
            reuse_archived_rankings=args.reuse_archived_rankings,
            max_consecutive_transport_failures=args.max_consecutive_transport_failures,
        )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
