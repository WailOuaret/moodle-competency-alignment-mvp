#!/usr/bin/env python3
"""Mode A unified archived-result reproduction script for Tables 3–6 (December 13 update).

Independently recomputes metrics, confidence intervals, and checksums from preserved predictions
without running LLM inference:
  - Always runs:
      * Frozen F2 artifact SHA-256 & deterministic parity check
      * Table 5 (all 3 CC BY 4.0 OATutor panels: College Algebra, Elementary Algebra, Intro Statistics)
  - Automatically runs when authorized private data directories are present (included in the
    supervisor ZIP; kept out of the public GitHub repository):
      * Table 3a: UTC417 Joint (J_Q_1024) vs. Two-Stage (T_Q_512_512)
      * Table 3b: UTC417 Evidence Recovery (r0 vs. epoch2_D0_LEGACY_STRICT)
      * Table 3c: P6 Fixed-Authorization Targeted Evidence Recovery (76 fragments, 101 links)
      * Table 4:  UTC417 Corrected ID-Keyed F2 Grouped OOF (B-LBG-C & B-EF) + Full-Dev Parity Check

Writes JSON + Markdown summary report to --out-dir (default: results/reproduced_dec13).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "evaluation"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "f2_filtering"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "evidence_recovery"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "external_validation"))

from metrics import per_item_counts, pooled, prf  # noqa: E402
from run_oatutor_panel import evaluate_archived_panel  # noqa: E402
from run_recovery import evaluate_p6  # noqa: E402
from train_and_eval_f2 import reproduce_utc417_f2, verify_artifact  # noqa: E402


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def reproduce_utc417_architecture_and_recovery(utc_dir: Path) -> dict[str, Any]:
    """Recompute Table 3a (Joint vs Two-Stage) and Table 3b (UTC417 Evidence Recovery)."""
    refs = {k: set(v) for k, v in json.loads((utc_dir / "REFERENCES.scoring_only.json").read_text(encoding="utf-8")).items()}
    iids = sorted(refs)
    out: dict[str, Any] = {"n_items": len(iids)}

    for label, fname in (("J_Q_1024", "J_Q_1024.jsonl"), ("T_Q_512_512", "T_Q_512_512.jsonl")):
        p = utc_dir / fname
        if p.exists():
            rows = _load_jsonl(p)
            preds = {r["item_id"]: r.get("accepted_ids") or [] for r in rows}
            c = per_item_counts(preds, refs, iids)
            tp, fp, fn = pooled(c, iids)
            prec, rec, f1 = prf(tp, fp, fn)
            out[label] = {"tp": tp, "fp": fp, "fn": fn, "p": round(prec, 4), "r": round(rec, 4), "f1": round(f1, 4)}

    rp_path = utc_dir / "REPLAY_PREDICTIONS.json"
    if rp_path.exists():
        rp = json.loads(rp_path.read_text(encoding="utf-8"))
        rec_out: dict[str, Any] = {}
        for arm_key in ("r0", "epoch2_D0_LEGACY_STRICT"):
            if arm_key in rp:
                c = per_item_counts(rp[arm_key], refs, iids)
                tp, fp, fn = pooled(c, iids)
                prec, rec, f1 = prf(tp, fp, fn)
                rec_out[arm_key] = {"tp": tp, "fp": fp, "fn": fn, "p": round(prec, 4), "r": round(rec, 4), "f1": round(f1, 4)}
        out["utc417_evidence_recovery"] = rec_out
    return out


def render_markdown(report: dict[str, Any]) -> str:
    lines = ["# December 13 Experimental Reproduction Summary (Mode A — Archived Verification)", ""]
    av = report["f2_artifact"]
    lines += [
        "## Frozen F2 Artifact Verification",
        f"- Model: `{av['model']}` (`{av['n_features']}` features, threshold `{av['threshold']}`)",
        f"- SHA-256: `{av['sha256']}` (verified: `{av['sha256_verified']}`)",
        f"- Parity smoke: high-rank prob `{av['parity_p_high']}` (keep=`{av['parity_keep_high']}`), low-rank prob `{av['parity_p_low']}` (keep=`{av['parity_keep_low']}`)",
        "",
    ]

    if "table3_utc417_architecture" in report:
        t3 = report["table3_utc417_architecture"]
        lines += ["## Table 3a & 3b — UTC417 Joint vs. Two-Stage & Evidence Recovery", "", "| Method | TP | FP | FN | Precision | Recall | Micro-F1 |", "|---|---:|---:|---:|---:|---:|---:|"]
        for k in ("J_Q_1024", "T_Q_512_512"):
            if k in t3:
                m = t3[k]
                lines.append(f"| `{k}` | {m['tp']} | {m['fp']} | {m['fn']} | {m['p']:.4f} | {m['r']:.4f} | **{m['f1']:.4f}** |")
        for k, m in t3.get("utc417_evidence_recovery", {}).items():
            lines.append(f"| `UTC417 recovery: {k}` | {m['tp']} | {m['fp']} | {m['fn']} | {m['p']:.4f} | {m['r']:.4f} | **{m['f1']:.4f}** |")
        lines.append("")

    if "table3_p6_recovery" in report:
        p6 = report["table3_p6_recovery"]
        lines += [
            "## Table 3c — P6 Fixed-Authorization Targeted Evidence Recovery (76 fragments, 101 S1 links)",
            "",
            "| Arm | S1 Evidenced (/101) | Retained E0 (/60) | Lost E0 | Recovered Missing (/41) | Outside Additions | Micro-F1 |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for k in ("E0", "J_L", "T", "R", "DL"):
            lines.append(
                f"| `{k}` | {p6[f'{k}_S1_ids_with_accepted_evidence']} | {p6[f'{k}_retained_E0_valid']} | "
                f"{p6[f'{k}_lost_E0_valid']} | {p6[f'{k}_recovered_E0_missing']} | "
                f"{p6['accepted_outside_S1_additions'].get(k, 0)} | {p6[f'assoc_{k}']['f1']:.4f} |"
            )
        rj = p6["f1_diff_R_minus_J_L"]
        lines += ["", f"- `R - J_L` paired course bootstrap delta F1: `{rj[0]:+.4f}` 95% CI `[{rj[1]:+.4f}, {rj[2]:+.4f}]`", ""]

    if "table4_utc417_f2" in report:
        t4 = report["table4_utc417_f2"]
        lines += [
            "## Table 4 — UTC417 Corrected ID-Keyed F2 Grouped OOF (23 Merged Groups)",
            "",
            "| Arm | Method | TP | FP | FN | Precision | Recall | Micro-F1 |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
        deltas = []
        for arm in ("B-LBG-C", "B-EF"):
            for lbl in ("matched_baseline", "corrected", "historical_legacy_pre_fix"):
                m = t4["arms"][arm][lbl]
                lines.append(f"| `{arm}` | `{lbl}` | {m['tp']} | {m['fp']} | {m['fn']} | {m['p']:.4f} | {m['r']:.4f} | **{m['f1']:.6f}** |")
            d = t4["arms"][arm]["corrected_minus_baseline"]
            deltas.append(f"- `{arm}` corrected minus baseline: `{d['delta_micro_f1']:+.4f}` 95% CI `[{d['ci95'][0]:+.4f}, {d['ci95'][1]:+.4f}]`")
        lines.append("")
        lines.extend(deltas)
        if "full_dev_retrain_vs_frozen" in t4:
            fr = t4["full_dev_retrain_vs_frozen"]
            lines.append(f"- Full-dev retrain vs. frozen artifact max |Δp|: `{fr['max_abs_probability_diff']:.3e}` (exact parity: `{fr['exact_parity_within_1e12']}`)")
        lines.append("")

    lines += ["## Table 5 — External OATutor Panels (Zero Retraining, Frozen UTC417 F2)", "", "| Panel | Arm | TP | FP | FN | Precision | Recall | Micro-F1 |", "|---|---|---:|---:|---:|---:|---:|---:|"]
    for pname, pdata in report["table5_oatutor"].items():
        for arm_lbl in ("B4_LBG_BM25_LLM", "B5_BGEM3_LLM", "B6_BGEM3_LLM_F2"):
            m = pdata["arms"][arm_lbl]
            lines.append(f"| `{pname}` ({pdata['n_items']}) | `{arm_lbl}` | {m['tp']} | {m['fp']} | {m['fn']} | {m['p']:.4f} | {m['r']:.4f} | **{m['f1']:.4f}** |")
        d = pdata["B6_minus_B5"]
        lines.append(f"| `{pname}` | `B6 - B5` (95% CI) | — | — | — | — | — | `{d['delta_f1']:+.4f} [{d['ci95'][0]:+.4f}, {d['ci95'][1]:+.4f}]` |")
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Mode A archived-result reproduction for Tables 3–6.")
    parser.add_argument("--data-root", type=Path, default=REPO_ROOT / "data", help="Root directory containing splits/, and optionally utc417/ and evidence_recovery/.")
    parser.add_argument("--artifact", type=Path, default=REPO_ROOT / "artifacts" / "f2" / "AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json")
    parser.add_argument("--fold-locks", type=Path, default=REPO_ROOT / "data" / "splits" / "utc417_fold_locks.json")
    parser.add_argument("--out-dir", type=Path, default=REPO_ROOT / "results" / "reproduced_dec13")
    parser.add_argument("--retrain-full-dev", action="store_true", help="Also refit full-dev F2 when UTC417 data is present.")
    args = parser.parse_args()

    # Support both repo layout (data/splits/oatutor_*) and standalone ZIP layout (data/external/oatutor_*)
    report: dict[str, Any] = {
        "mode": "archived_result_reproduction",
        "f2_artifact": verify_artifact(args.artifact),
        "table5_oatutor": {},
        "private_datasets_present": {},
    }

    for pname in ("college_algebra", "elementary_algebra", "intro_statistics"):
        candidates = [
            args.data_root / "splits" / f"oatutor_{pname}",
            args.data_root / "external" / f"oatutor_{pname}",
        ]
        pdir = next((p for p in candidates if (p / "items.jsonl").exists()), None)
        if pdir is not None:
            report["table5_oatutor"][pname] = evaluate_archived_panel(pname, pdir)

    utc_dir = args.data_root / "utc417"
    has_utc = (utc_dir / "PREDICTOR_ITEMS.jsonl").exists()
    report["private_datasets_present"]["utc417"] = has_utc
    if has_utc:
        report["table3_utc417_architecture"] = reproduce_utc417_architecture_and_recovery(utc_dir)
        report["table4_utc417_f2"] = reproduce_utc417_f2(
            utc_dir,
            fold_locks_path=args.fold_locks,
            artifact_path=args.artifact,
            retrain_full_dev=args.retrain_full_dev,
        )

    p6_dir = args.data_root / "evidence_recovery"
    has_p6 = (p6_dir / "p6_cohort_76.jsonl").exists() and (p6_dir / "p6_archived_responses.jsonl").exists()
    report["private_datasets_present"]["p6_evidence_recovery"] = has_p6
    if has_p6:
        report["table3_p6_recovery"] = evaluate_p6(
            p6_dir / "p6_cohort_76.jsonl",
            p6_dir / "p6_archived_responses.jsonl",
            p6_dir / "p6_meta.json",
        )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "REPRODUCED_TABLES.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    md = render_markdown(report)
    (args.out_dir / "REPRODUCED_TABLES.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
