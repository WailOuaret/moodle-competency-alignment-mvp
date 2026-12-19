# December 13 Experimental Reproduction Guide

This directory contains the portable experimental scripts, preserved verbatim LLM prompts, configurations, and evaluation harnesses required to reproduce the December 13, 2026 AARECO research update (Tables 3–6) on a Linux GPU server.

Two execution modes are supported:
- **Mode A (Archived-Result Reproduction)**: Independently verifies the frozen F2 artifact SHA-256 and recomputes every reported metric and 20,000-draw paired cluster bootstrap CI from archived predictions without running LLM inference.
- **Mode B (Full Experimental Reproduction & Additional-LLM Evaluation)**: Runs retrieval, LLM inference, evidence anchoring, F2 filtering, and evaluation from source data with checkpoint/resume, using either the default December 13 model (`qwen3.5:4b` via Ollama) or any compatible Ollama / OpenAI-compatible GPU endpoint (e.g., vLLM, TGI, SGLang).

---

## 1. Table-to-Script Mapping (Tables 3–6)

| Update Section / Table | Dataset & Population | Method & Model | Prompts & Config | Mode A (Archived) | Mode B (Full / New LLM) | Reported Expected Results |
|---|---|---|---|---|---|---|
| **Table 3a**: Joint vs. Two-Stage | UTC417 (417 fragments, 22 UTC competencies; supervisor ZIP only) | `J_Q_1024` vs. `T_Q_512_512` (`qwen3.5:4b`, `temp=0`, `think=false`, `seed=42`) | `experiments/prompts/joint_and_twostage.py`, `experiments/configs/dec13_experiments.json` | `experiments/evaluation/reproduce_tables.py` | `experiments/joint_generation/run_joint.py` & `experiments/two_stage_generation/run_two_stage.py` | Joint: `TP=170, FP=201, FN=175, F1=0.4749`; Two-Stage: `TP=118, FP=153, FN=227, F1=0.3831` |
| **Table 3b**: UTC417 Evidence Recovery | UTC417 (417 fragments; supervisor ZIP only) | `r0` before recovery vs. `epoch2_D0_LEGACY_STRICT` after recovery | `experiments/prompts/joint_and_twostage.py` (`repair_prompt`) | `experiments/evaluation/reproduce_tables.py` | `experiments/two_stage_generation/run_two_stage.py` + recovery | `r0`: `TP=100, FP=75, FN=245, F1=0.3846`; after recovery: `TP=123, FP=95, FN=222, F1=0.4369` |
| **Table 3c**: P6 Fixed-Authorization Recovery | 76 deduplicated UTC fragments, 101 frozen `S1` links (38 Stratum A / 38 Stratum B; supervisor ZIP only) | `E0`, `J`, `J_L`, `T`, `R`, `DL` (`qwen3.5:4b`, `temp=0`, `num_predict=2048`) | `experiments/prompts/evidence_recovery_prompts.py`, `data/splits/p6_protocol_lock.json` | `experiments/evidence_recovery/run_recovery.py --mode archived` | `experiments/evidence_recovery/run_recovery.py --mode full` | `J`: 11 unauthorized; `J_L`: 28/101 (36 lost, 4 rec.); `T`: 63/101 (13 lost, 16 rec.); **`R`: 78/101 (0 lost, 18 rec., 38 calls)**; `R - J_L` F1 `+0.133 [+0.027, +0.251]` |
| **Table 4**: Corrected ID-Keyed F2 Filtering | UTC417 (417 fragments, 9,174 pairs, 23 merged course groups; supervisor ZIP only) | Nested 5×4 `GroupKFold`, `LogisticRegression(C=0.1, liblinear, balanced, seed=17)`, `threshold=0.40`, sequential graph rule | `artifacts/f2/AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json`, `data/splits/utc417_fold_locks.json` | `experiments/f2_filtering/train_and_eval_f2.py --utc417-dir data/utc417 --retrain-full-dev` | Same script (deterministic exact training & full-dev parity check `<= 1e-12`) | `B-LBG-C`: `0.5061 -> 0.6030267753` (`TP=259, FP=255, FN=86`, `+0.0969 [0.0639, 0.1351]`); `B-EF`: `0.4787 -> 0.5514` (`236/275/109`, `+0.0727 [0.0429, 0.1074]`). *(Historical `0.6181818` was pre-fix only.)* |
| **Table 5**: External OATutor Panels | College Algebra (125 / 54 clusters), Elementary Algebra (200 / 71), Intro Statistics (150 / 59); **public CC BY 4.0** | `B4` (LBG-BM25+LLM), `B5` (BGE-M3+LLM), `B6` (`B5` + frozen UTC417 F2, zero retraining), top-1 baselines | `experiments/prompts/oatutor_prompts.py`, `data/splits/oatutor_*/` | `experiments/external_validation/run_oatutor_panel.py --panel <name> --mode archived` | `experiments/external_validation/run_oatutor_panel.py --panel <name> --mode full` | CA: `B4 0.6178 / B5 0.5745 / B6 0.5850`; EA: `B4 0.5378 / B5 0.5495 / B6 0.5947` (`+0.0453`); STATS: `B4 0.3722 / B5 0.2706 / B6 0.3168` (`+0.0463`) |
| **Table 6**: Additional Diagnostics & Lifecycle | ScienceQA (`54` items), Fishtank, MathFish, OATutor 20-transition revision, UTC P456/O8 | Aggregate summary & deterministic maintenance runtime | `results/summary/`, `src/aareco_maintenance/` | `results/summary/december_external_confirmation.csv` & `pytest tests/test_maintenance_runtime.py` | See `data/README.md` for upstream dataset acquisition | Preserves negative findings (ScienceQA F2 `28/54 -> 21/54`; EA E5 top-1 `0.6420`; STATS TF-IDF top-1 `0.4201`) |

---

## 2. Linux GPU Server Setup (UTC Server)

### Prerequisites
- Linux x86_64 with NVIDIA GPU + CUDA 12.x drivers (or CPU fallback via `--device cpu`)
- Python 3.12 (verified on `3.12.10`)
- [Ollama](https://ollama.com/) **or** an OpenAI-compatible inference server (vLLM / TGI / SGLang)

### Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip

# 1. Install PyTorch matching your server's CUDA version (example for CUDA 12.4):
pip install torch==2.6.0 --index-url https://download.pytorch.org/whl/cu124

# 2. Install base library + experimental dependencies:
pip install -r requirements.txt -r experiments/requirements-experiments.txt
pip install -e . --no-deps
```

### Model & Embedding Acquisition (Mode B only)

```bash
# Default LLM via Ollama:
ollama pull qwen3.5:4b

# Dense embedding models are downloaded automatically from Hugging Face on first Mode B run:
#   - BAAI/bge-m3                     (pinned revision: 5617a9f61b028005a4858fdac845db406aefb181)
#   - intfloat/multilingual-e5-base   (pinned revision: d128750597153bb5987e10b1c3493a34e5a4502a)
# Optional offline cache override:
export HF_HOME=/path/to/hf_cache
export AARECO_DEVICE=cuda
```

---

## 3. Reproducible Execution Commands

### Mode A — Archived-Result Verification (No LLM Inference, < 10 seconds)

Verifies the frozen F2 SHA-256 (`cd1f9465...`), runs deterministic F2 parity checks, reproduces all three OATutor panels (Table 5), and automatically reproduces UTC417 (Tables 3a, 3b, 4) and P6 (Table 3c) whenever `data/utc417/` and `data/evidence_recovery/` are present (included in the authorized supervisor ZIP):

```bash
bash experiments/run_all.sh --mode archived --out-dir results/reproduced_dec13
```

Or invoke directly with Python:

```bash
# Unified Table 3–5 archived verifier + full-dev F2 refit check:
python3 experiments/evaluation/reproduce_tables.py \
  --out-dir results/reproduced_dec13 \
  --retrain-full-dev

# Verify F2 artifact only:
python3 experiments/f2_filtering/train_and_eval_f2.py --verify-artifact

# Run automated verification tests:
pytest tests/research/test_f2_artifact_parity.py tests/research/test_f2_rank_features.py tests/research/test_f2_runtime.py -v
```

### Mode B — Full Reproduction with Default Model (`qwen3.5:4b`)

```bash
# Run all available panels end-to-end with checkpoint/resume:
bash experiments/run_all.sh \
  --mode full \
  --model qwen3.5:4b \
  --backend ollama \
  --host http://127.0.0.1:11434 \
  --device cuda \
  --out-dir results/full_qwen35_4b
```

Individual table commands:

```bash
# Table 5: OATutor panel (college_algebra | elementary_algebra | intro_statistics)
python3 experiments/external_validation/run_oatutor_panel.py \
  --panel elementary_algebra \
  --mode full \
  --backend ollama \
  --model qwen3.5:4b \
  --device cuda \
  --out-dir results/full_qwen35_4b/oatutor

# Table 3a: UTC417 Joint vs. Two-Stage (requires authorized data/utc417/)
python3 experiments/joint_generation/run_joint.py \
  --data-dir data/utc417 \
  --out results/full_qwen35_4b/utc417_joint.jsonl \
  --model qwen3.5:4b

python3 experiments/two_stage_generation/run_two_stage.py \
  --data-dir data/utc417 \
  --out results/full_qwen35_4b/utc417_twostage.jsonl \
  --model qwen3.5:4b

# Table 3c: P6 Fixed-Authorization Evidence Recovery (requires authorized data/evidence_recovery/)
python3 experiments/evidence_recovery/run_recovery.py \
  --data-dir data/evidence_recovery \
  --mode full \
  --out results/full_qwen35_4b/p6_responses.jsonl \
  --model qwen3.5:4b
```

### Evaluating Additional LLMs on the UTC GPU Server

All Mode B scripts accept `--model`, `--backend` (`ollama` or `openai_compatible`), and `--host` while holding candidate lists, verbatim prompts, exact-substring anchoring, frozen F2 filtering, and cluster bootstrap evaluation strictly constant:

```bash
# Example 1: Evaluate another Ollama model (e.g. qwen2.5:14b or llama3.1:8b)
ollama pull llama3.1:8b
bash experiments/run_all.sh --mode full --backend ollama --model llama3.1:8b --device cuda --out-dir results/eval_llama31_8b

# Example 2: Evaluate a model served by vLLM / TGI (OpenAI-compatible API)
export OPENAI_API_KEY="optional-token"
bash experiments/run_all.sh \
  --mode full \
  --backend openai_compatible \
  --host http://127.0.0.1:8000/v1 \
  --model meta-llama/Llama-3.1-8B-Instruct \
  --device cuda \
  --out-dir results/eval_vllm_llama31_8b
```

*Note: Fresh Mode B inference may differ slightly from archived December 13 outputs depending on model weights, quantization, CUDA kernel determinism, or Ollama/vLLM runtime versions. Always keep archived-result verification (Mode A) distinct from fresh inference (Mode B).*

---

## 4. Historical Notes & Known Limitations

1. **Corrected vs. Legacy F2 (`0.6030267753` vs. `0.618181818`)**: The historical `0.6181818` UTC417 F1 came from a rank/score join defect where scores ordered by canonical competency ID were indexed by rank position. The corrected ID-keyed model (`AARECO_F2_SCORE_BY_COMPETENCY_ID_V1`, SHA-256 `cd1f946595ecbf50352c7dd0dc8ded9350daf92f0e2c909356d39b538cfb8edf`) reproduces `0.6030267753` (`TP=259, FP=255, FN=86`) on `B-LBG-C`.
2. **scikit-learn `GroupKFold` Tie Ordering**: Historical nested CV ran on `scikit-learn 1.9.1` (verified identically on `1.10.0`). Older versions (`<= 1.8`) can break equal-size group ties differently. `data/splits/utc417_fold_locks.json` locks the exact 5 outer folds and 23 duplicate-merged groups so training is reproducible across versions.
3. **Preserved Negative Results**: On College Algebra, lexical `B4` (`0.6178`) outperforms `B6` (`0.5850`). On Elementary Algebra and Intro Statistics, frozen F2 reliably improves its dense LLM parent (`B6 - B5` `+0.0453` and `+0.0463`), but single-ID retrieval rules without textual evidence (`E5 top-1: 0.6420`, `TF-IDF top-1: 0.4201`) achieve higher provider-tag F1. On single-label ScienceQA (`54` items), F2 reduced top-1 agreement (`28/54 -> 21/54`).
4. **Public vs. Authorized Private Data**: Public GitHub includes all scripts, prompts, frozen F2 JSON weights, split locks, and CC BY 4.0 OATutor panels. Restricted UTC educational text and annotations (`data/utc417/`, `data/evidence_recovery/`) are excluded from public GitHub and supplied exclusively through the authorized supervisor package (`AARECO_Experimental_Reproduction_Dec13.zip`).
