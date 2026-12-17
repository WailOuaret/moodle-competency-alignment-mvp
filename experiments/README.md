# Experiments and Reproducibility Guide

This directory documents the experimental protocols, frozen configurations, dataset acquisition rules, and reproduction commands for AARECO.

## 1. Frozen Model and Runtime Configurations

| Component | Configuration | Notes |
|---|---|---|
| Primary local LLM | `qwen3.5:4b` via local Ollama (`http://127.0.0.1:11434`) | `temperature=0`, `think=false`, `num_ctx=8192`, `num_predict=600` (external confirmation); seeds `17`, `23`, `41` for multi-seed checks. |
| Auxiliary evidence verifier (RQ-E) | `gemma3:4b` via local Ollama | Used exclusively as an independent counterfactual verifier on 290 pairs (1,450 calls). |
| Dense encoders (F2 ranker suite) | `BAAI/bge-m3`, `intfloat/multilingual-e5-base`, cross-encoder/NLI models | Loaded via `src/moodle_competency/f2_rankers.py`; weights are downloaded from Hugging Face and kept outside Git. |
| Corrected F2 filter | `AARECO_F2_SCORE_BY_COMPETENCY_ID_V1` | Threshold `0.40`, 22 ID-keyed rank-plus-source features (`src/moodle_competency/f2_rank_features.py`, `src/moodle_competency/f2_runtime.py`). Locked artifact SHA-256: `cd1f946595ecbf50352c7dd0dc8ded9350daf92f0e2c909356d39b538cfb8edf`. |
| Graph post-filter | `december-sequential-immediate-child-v1` | Removes a parent competency when an immediate child competency is also selected (`src/moodle_competency/f2_runtime.py`). |

## 2. Datasets, Splits, and Licensing

Do not redistribute restricted or third-party datasets inside this repository.

| Dataset | Role | Split / Clustering | Acquisition & License Notes |
|---|---|---|---|
| **MVP Moodle Corpus** (`data/processed/`, `data/gold/`) | Publicly tracked unit/regression corpus (UTC GI MVP subset) | Fragment-level & resource-level frozen reference sets | Included in `data/` for deterministic pipeline verification (`scripts/verify_frozen.py`). |
| **UTC417** (French UTC corpus) | Internal development panel (417 items, 345 positive links, 23 duplicate-merged groups) | 5-fold `GroupKFold` (stable sort, sklearn >= 1.9.1) | Restricted institutional curriculum data. Kept private on local machine; never published to GitHub. |
| **OATutor** (College Algebra, Elementary Algebra, Introductory Statistics) | College Algebra (exposed dev, 275 items); Elementary Algebra (untouched primary, 200 items, 71 lessons); Intro Statistics (untouched secondary, 150 items, 59 lessons) | Lesson-cluster paired bootstrap (`20,000` draws, seed `20261213`) | Open-source content from [OATutor](https://github.com/CAHLR/OATutor). Acquire directly from upstream and lock panel hashes before opening references. |
| **ScienceQA** | Single-label auxiliary diagnostic (100 text-only rows, 321-skill train-only catalogue) | 27-category conditional bootstrap | Public Parquet dataset from Hugging Face; ineligible for multilabel primary transfer because published labels are single strings. |
| **DBE-KT22** (planned next external provider) | Candidate second independent provider | To be pre-registered before inference | Requires manual download from Dataverse (`doi:10.26193/6DZWOH`) after reading license terms (`KCs`, `Questions`, `Question_KC_Relationships` only). |

## 3. Experiments by Research Question

### RQ1: Candidate Retrieval and Baselines (Lexical vs. Dense)
- **Implementation**: `src/moodle_competency/retrieval.py` (BM25), `src/moodle_competency/f2_rankers.py` (TF-IDF, BM25, BGE-M3, E5, cross-encoder, RRF).
- **MVP pipeline scripts**:
  ```bash
  python scripts/06_retrieve_bm25_candidates.py
  python scripts/15_evaluate_bm25.py
  ```

### RQ2: Constrained LLM Selection, Evidence Validation, and Two-Stage Locking
- **Implementation**:
  - Single-stage / constrained Ollama alignment: `src/moodle_competency/ollama_alignment.py`, `src/moodle_competency/llm_validation.py`
  - Authorization & competency identifier locking: `src/moodle_competency/lock_contract.py`, `src/moodle_competency/locked_stage2.py`, `src/moodle_competency/production_stage2.py`
  - Source-grounded evidence policies: `src/moodle_competency/research_evidence_policies.py`
- **MVP evaluation scripts**:
  ```bash
  python scripts/07_build_llm_tasks.py
  python scripts/29_run_ollama_constrained.py
  python scripts/30_evaluate_ollama_constrained.py
  python scripts/22_evaluate_resource_level.py
  python scripts/23_run_graph_checks.py
  ```

### RQ3: Corrected F2 Precision Filtering and Statistical Evaluation
- **Implementation**: `src/moodle_competency/f2_rank_features.py`, `src/moodle_competency/f2_runtime.py`.
- **Verification tests** (validates ID-keyed feature parity, removal-only invariant, sequential graph rule, and locked SHA-256 enforcement):
  ```bash
  pytest tests/research/test_f2_rank_features.py tests/research/test_f2_runtime.py
  ```
- **Paired cluster bootstrap**: 20,000 draws (`seed=20261209` on UTC417 23 groups; `seed=20261213` on OATutor lesson clusters with Holm correction for secondary contrasts).

### RQ4: Fixed-Authorization Targeted Evidence Recovery (P6) and Lifecycle Maintenance (P456)
- **Implementation**: `src/aareco_maintenance/` (`core.py`, `store.py`, `delta.py`, `generic_prov.py`, `cli.py`), `service/maintenance_runtime.py`.
- **Verification tests**:
  ```bash
  pytest tests/test_maintenance_runtime.py tests/research/test_lock_contract.py tests/research/test_locked_policy_contract.py
  ```

### RQ5: End-to-End FastAPI Service and Moodle Plugin Integration
- **Implementation**: `service/main.py`, `service/alignment_adapter.py`, `moodle-plugin/compalign/`.
- **Verification tests**:
  ```bash
  pytest tests/service/
  pytest tests/test_verify_frozen.py tests/test_core_result_regression.py
  python scripts/scaling_checks.py
  ```
