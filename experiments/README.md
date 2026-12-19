# AARECO Experimental Reproducibility Guide (December 13, 2026)

This directory contains the reproducible experimental code, verbatim prompts, frozen model verification, and evaluation scripts corresponding to the December 13, 2026 research progress update (*"AARECO: Research progress update — Work following the manuscript of 5 December 2026"*) and its same-day continuation panels (`20261213T012003Z`).

---

## 1. Exact Mapping to the December 13, 2026 Research Update

The four tables in the December 13 PDF are **unnumbered**. To avoid inventing table numbering, every experiment is mapped below by exact PDF section and table heading alongside its companion continuation panels:

| Report Section / Table Heading | Scope | Data Availability | Entry Point |
|---|---|---|---|
| **Sec. 1 (inline):** UTC417 Joint (`0.4749`, 417 reqs) vs Two-Stage (`0.3831`, 797 reqs) | 417 UTC fragments | Restricted (supervisor ZIP) | `experiments/joint_generation/run_joint.py`, `experiments/two_stage_generation/run_two_stage.py` |
| **Sec. 1 (unnumbered table):** *Evidence recovery (UTC417)* (`0.3846 -> 0.4369`) | 417 UTC fragments | Restricted (supervisor ZIP) | `experiments/evidence_recovery/run_utc417_recovery.py` |
| **Continuation (`20261213T012003Z`):** P6 Targeted Evidence Recovery (`E0/J/J_L/T/R/DL`) | 76 UTC fragments (101 links) | Restricted (supervisor ZIP) | `experiments/evidence_recovery/run_recovery.py` |
| **Sec. 2 (unnumbered table):** UTC417 Corrected F2 (`B-LBG-C 0.5061 -> 0.6030`, `B-EF 0.4787 -> 0.5514`) | 417 UTC fragments, 23 merged groups | Frozen artifact public; UTC417 training data restricted | `experiments/f2_filtering/train_and_eval_f2.py` |
| **Sec. 3 (unnumbered table):** *OATutor: a new external evaluation* (College Algebra, 125 steps) + **Continuation:** Elementary Algebra (200) & Intro Statistics (150) | 475 OATutor steps, 184 lesson clusters | Public (CC BY 4.0) | `experiments/external_validation/run_oatutor_panel.py` |
| **Sec. 3 (unnumbered table):** *Other datasets investigated* & **Sec. 4:** *Maintaining evidence when resources change* | ScienceQA (54), OATutor 20-transition revision, Fishtank (151), MathFish (400), UTC P456/O8, UniSkill, DBE-KT22, SmartSTEM | Public summaries & OATutor/ScienceQA archives; UTC/external access noted per row | `experiments/evaluation/reproduce_tables.py`, `results/summary/additional_diagnostics_and_lifecycle.csv` |

---

## 2. Environment Setup

Historical reference environment: **Python 3.12.10**, `scikit-learn 1.9.1` (bit-identical on `1.10.0`), `numpy 2.5.5`, `scipy 1.18.1`, `rank-bm25 0.2.2`, `joblib 1.6.0`, `torch 2.6.0+cu124`, `transformers 5.27.0`, `sentence-transformers 6.3.0`.

```bash
pip install -e .
pip install -r experiments/requirements-experiments.txt
```

**Note on `GroupKFold` splits:** `scikit-learn >= 1.9.1` reproduces both outer (5-fold) and inner (4-fold) `GroupKFold` splits identically to `data/splits/utc417_fold_locks.json`. `train_and_eval_f2.py` explicitly verifies outer fold parity and zero group leakage across both outer and inner splits.

---

## 3. Mode A — Archived Reproduction (Zero LLM Calls, ~3 seconds)

Reproduces all archived metrics, 20,000-draw paired cluster bootstrap intervals, frozen F2 SHA-256 verification (`cd1f946595ecbf50352c7dd0dc8ded9350daf92f0e2c909356d39b538cfb8edf`), and diagnostics/lifecycle tables:

```bash
bash experiments/run_all.sh
```

Or run steps individually:

```bash
# 1. Verify frozen F2 artifact (works in both public & supervisor environments)
python experiments/f2_filtering/train_and_eval_f2.py --verify-artifact

# 2. Reproduce all archived tables & diagnostics
python experiments/evaluation/reproduce_tables.py --out-dir results/reproduced_archived

# 3. Run reproducibility and F2 contract tests
python -m pytest -q \
  tests/research/test_f2_artifact_parity.py \
  tests/research/test_f2_rank_features.py \
  tests/research/test_lock_contract.py \
  tests/research/test_locked_policy_contract.py \
  tests/research/test_reproducibility_contracts.py
```

When running in the full GitHub repository checkout (which also includes the FastAPI alignment `service/`), the service-level runtime tests can additionally be executed via:

```bash
python -m pytest -q tests/research/test_f2_runtime.py tests/test_maintenance_runtime.py
```

### Curated Summary CSVs (`results/summary/`)

- `results/summary/utc417_f2_correction.csv` — UTC417 corrected F2 grouped OOF results (Sec. 2).
- `results/summary/oatutor_external_confirmation.csv` — OATutor College Algebra, Elementary Algebra, and Intro Statistics results (Sec. 3 & continuation).
- `results/summary/p6_evidence_recovery.csv` — P6 76-fragment targeted evidence recovery comparison.
- `results/summary/additional_diagnostics_and_lifecycle.csv` — ScienceQA (54), Fishtank (151), MathFish (400), OATutor 20-transition revision (`R0..R8`), UTC P456/O8 maintenance (`143` vs `143` planned requests; `0.4889` vs `0.4000` on 24 unchanged items), UniSkill, DBE-KT22, and SmartSTEM (preserving negative results, limitations, and access tiers).

---

## 4. Mode B — Fresh End-to-End Inference

All Mode B runners support local Ollama (`--backend ollama`, default `qwen3.5:4b` at `http://127.0.0.1:11434`) or OpenAI-compatible endpoints (`--backend openai`).

### Checkpoint Isolation & Failure Handling

- Every Mode B checkpoint (`<out>.jsonl`) is paired with a locked manifest (`<out>.run_lock.json`) storing `model`, resolved `model_digest`, `backend`, `prompt_hashes`, `dataset_sha256`, `retrieval_config`, and `generation_params`.
- Resuming a checkpoint with any incompatible parameter raises `CheckpointIncompatibleError`.
- Every request records `raw_response`, `content`, `status`, `done_reason`, `prompt_tokens`, `output_tokens`, `elapsed_s`, and `error`.
- A transport circuit breaker (`--max-consecutive-transport-failures`, default `5`) stops execution cleanly on repeated server/network failures.

### Public External Validation (OATutor — includes Top-1 Baselines + B4 + B5 + Frozen B6)

```bash
python experiments/external_validation/run_oatutor_panel.py \
  --panel college_algebra --mode full --model qwen3.5:4b \
  --out-dir results/run_oatutor_ca
```

Computes all 5 original top-1 retrieval baselines (`B0_BM25_TOP1`, `B0_TFIDF_TOP1`, `B1_E5_TOP1`, `B2_BGE_TOP1`, `B3_RRF_BGE_TOP1`), `B4_LBG_BM25_LLM`, `B5_BGEM3_LLM`, and `B6_BGEM3_LLM_F2` under the matched evaluation protocol. Add `--limit 2` for a quick live smoke test.

### Supervisor Archive Only (Restricted UTC417 & P6 Data)

```bash
# UTC417 Joint Generation (J_Q_1024, exact 08e12eb decoding + find_literal_source_spans + d2_prefer_child)
python experiments/joint_generation/run_joint.py --model qwen3.5:4b --out-dir results/run_joint

# UTC417 Two-Stage Generation (T_Q_512_512, selection lock + d2_prefer_child)
python experiments/two_stage_generation/run_two_stage.py --model qwen3.5:4b --out-dir results/run_two_stage

# UTC417 Evidence Recovery (fresh inference from locked Stage-1 selection, preserving valid E0)
python experiments/evidence_recovery/run_utc417_recovery.py --mode full --model qwen3.5:4b --out-dir results/run_utc417_recovery

# P6 Targeted Evidence Recovery (76 fragments, 101 links)
python experiments/evidence_recovery/run_recovery.py --mode full --model qwen3.5:4b --out-dir results/run_p6

# UTC417 Corrected F2 nested 5x4 GroupKFold OOF + full-dev refit parity check
python experiments/f2_filtering/train_and_eval_f2.py \
  --verify-artifact --utc417-dir data/utc417/f2_inputs --retrain-full-dev
```
