# AARECO Research Status and Handoff

**Checkpoint date:** 13 December 2026  
**Latest completed campaign:** Final Research and Readiness Campaign (`20261213T012003Z`)  
**Status:** Active research prototype; human semantic evaluation deferred by scope.

This document summarizes the exact point at which experimental work stopped so that supervisors and collaborators can review verified findings and continue directly without reading historical session logs.

---

## 1. Current Implemented Method and Configuration

The active pipeline implemented in `src/moodle_competency/`, `src/aareco_maintenance/`, `service/`, and `moodle-plugin/compalign/` consists of:

1. **Candidate retrieval**: Lexical (BM25 / TF-IDF) and dense (`BAAI/bge-m3`, `intfloat/multilingual-e5-base`, cross-encoder/NLI suite in `src/moodle_competency/f2_rankers.py`) retrieval over the target competency catalogue.
2. **Constrained LLM selection**: Local `qwen3.5:4b` served via Ollama (`temperature=0`, `think=false`, `num_ctx=8192`, `num_predict=600`) constrained to shortlisted competency IDs (`src/moodle_competency/ollama_alignment.py`).
3. **Authorization and competency identifier locking**: Fixed-authorization contract preventing Stage-2 evidence extraction or refresh from adding or substituting unauthorized competency IDs (`src/moodle_competency/lock_contract.py`, `locked_stage2.py`, `production_stage2.py`).
4. **Source-grounded evidence extraction and validation**: Exact contiguous substring verification against the normalized source text, with UTF-8/codepoint coordinate checks (`src/moodle_competency/llm_validation.py`, `research_evidence_policies.py`).
5. **Targeted evidence regeneration**: Refreshing only missing or stale evidence under fixed authorization (`src/aareco_maintenance/core.py`, `delta.py`).
6. **Corrected F2 precision filter (shadow/experimental runtime)**: 22 ID-keyed rank-plus-source features (`AARECO_F2_SCORE_BY_COMPETENCY_ID_V1`, threshold `0.40`, locked SHA-256 `cd1f946595ecbf50352c7dd0dc8ded9350daf92f0e2c909356d39b538cfb8edf`), removal-only (never adds competencies), followed by the sequential immediate-child graph rule (`december-sequential-immediate-child-v1`, `src/moodle_competency/f2_runtime.py`).
7. **Versioned provenance ledger and Moodle teacher review**: Signed SQLite maintenance store (`src/aareco_maintenance/store.py`, `service/maintenance_runtime.py`) integrated with the `local_compalign` Moodle plugin (`moodle-plugin/compalign/`), where teacher reviews are append-only and official Moodle competency tables remain untouched when writeback is disabled.

---

## 2. Datasets Evaluated

| Dataset | Split / Scope | Evaluation Role | Label Structure |
|---|---|---|---|
| **UTC417** (French UTC corpus, restricted) | 417 items, 345 positive links, 23 duplicate-merged groups (5-fold `GroupKFold`) | Internal development & F2 training/verification | Multilabel institutional competency links |
| **UTC P6 locked cohort** (restricted) | 76 fragments, 101 authorized links | Controlled evidence-recovery design study | Locked authorized competency links |
| **OATutor College Algebra** | 275 items (exposed development) | Error diagnosis & bounded method development (`C1`, `C2`, `C3`) | Provider knowledge-component (KC) tags (~1 tag/item) |
| **OATutor Elementary Algebra** | 200 steps, 71 lesson clusters (untouched primary) | Independent external confirmation (`20261213T012003Z`) | Provider KC tags |
| **OATutor Introductory Statistics** | 150 steps, 59 lesson clusters (untouched secondary) | Independent external confirmation (`20261213T012003Z`) | Provider KC tags |
| **ScienceQA** | 100 text-only rows, 321-skill train-only catalogue | Auxiliary single-label diagnostic only | Single string skill label (ineligible for multilabel transfer) |

---

## 3. Strongest Verified Results

1. **Corrected F2 internal development verification (UTC417 grouped OOF)**:
   - An audit discovered a rank/score join defect in the historical legacy F2 fit (`0.6181818`, TP 255 / FP 225 / FN 90).
   - After fixing the join so scores are keyed by competency ID (`AARECO_F2_SCORE_BY_COMPETENCY_ID_V1`), the verified corrected F2 micro-F1 is **0.6030268** (TP 259 / FP 255 / FN 86), still `+0.0969` `[+0.0639, +0.1351]` above the matched unfiltered baseline (`0.5061148`). Both numbers are preserved; `0.6181818` must not be cited as the corrected F2 result.
2. **External replication of the F2 precision effect on untouched OATutor courses** (pooled micro-F1 against provider tags; 95% lesson-cluster bootstrap, 20,000 draws, seed `20261213`):
   - **Elementary Algebra** (primary): `B5` (dense + LLM) `0.5495` -> `B6` (`B5` + frozen corrected F2) **0.5947** (`B6 - B5 = +0.0453 [+0.0253, +0.0672]`, `p < 0.001`). F2 removes 37 provider-untagged acceptances at a cost of 1 tagged acceptance.
   - **Introductory Statistics** (secondary): `B5` `0.2706` -> `B6` **0.3168** (`B6 - B5 = +0.0463 [+0.0225, +0.0688]`, `p < 0.001`). F2 removes 71 untagged acceptances at a cost of 3 tagged acceptances.
3. **Fixed-authorization targeted evidence recovery (P6, 76 UTC fragments, 101 authorized links)**:
   - Joint regeneration without lock (`J`) re-selects (`Jaccard = 0.23`) and introduces 11 unauthorized links.
   - Joint regeneration with post-hoc lock (`J_L`) blocks additions (`0` unauthorized) but silently drops 36 previously valid evidenced links (`28/101` evidenced, 76 calls).
   - Full locked Stage-2 extraction (`T`) reaches `63/101` evidenced (`13` lost, `16` recovered, 76 calls).
   - Targeted refresh of missing evidence only (`R`) reaches **78/101** evidenced (`0` lost, `18` recovered, `0` unauthorized) in **38 calls** (`R - J_L` F1 `+0.133 [+0.027, +0.251]`).
4. **Exploratory evidence perturbation (RQ-E) and review prioritization (RQ-Q)**:
   - On 290 pairs verified independently by `gemma3:4b` (1,450 calls), the extracted quote preserves verifier belief substantially better than an equal-length random span (`+0.45 [+0.37, +0.51]`).
   - Frozen rankers front-load untagged links for teacher review well above random (Elementary Algebra AURC `0.23-0.25` vs `0.50` random).
5. **Live Moodle end-to-end pilot (P8, isolated Moodle 5.2.1+ on Windows)**:
   - Verified full chain: `local_compalign` PHP plugin -> allow-listed proxy -> FastAPI service -> Ollama (`qwen3.5:4b`) -> corrected F2 shadow -> exact-evidence validator -> signed SQLite ledger -> append-only teacher reviews.
   - Stored quotes were `9/9` and `8/8` exact substrings; edits triggered staleness detection and refreshed evidence from the new paragraph; official Moodle competency tables remained unchanged (`0 -> 0`); student role had no plugin capabilities; idempotent re-requests were reused without calling the service.

---

## 4. Methods Investigated That Did Not Improve Results (Negative Findings)

- **LLM selector vs. lexical comparator and one-ID retrieval baselines**: On untouched OATutor panels, `B6` is not shown to beat lexical `B4` (`+0.0569 [-0.0020, +0.1167]` n.s. on Elementary Algebra; `-0.0554 [-0.1430, +0.0275]` n.s. on Intro Statistics, where dense `B5` trails `B4` by `-0.1017`). Furthermore, trivial one-ID retrieval rules with no LLM or textual evidence achieve higher provider-tag F1 (`E5 top-1 = 0.6420` on Elementary Algebra; `TF-IDF top-1 = 0.4201` on Intro Statistics) because the metric rewards matching ~1 tag/item while 4B LLM arms over-select (`1.0-1.4` IDs/item).
- **Development candidates rejected under pre-registered rule (College Algebra, 275 items)**:
  - `C1` (partial decoder keeping valid proposals from partially invalid responses): `B4 +0.004`, `B5 -0.001` (rejected because rule required both `>= 0`; note that in predeclared external sensitivity on EA/STATS it helped `B4` by `+0.029`/`+0.031`, warranting pre-registration on a future panel).
  - `C2` (constrained source-unit evidence by construction): eliminated invalid outputs (`0` invalid, empty outputs `46 -> 7`) but reduced micro-F1 by `-0.029 [-0.061, +0.005]`. Strict quote validation had been acting as an implicit abstention filter removing untagged links; making evidence valid by construction lowered precision more than it raised recall.
  - `C3` (TF-IDF shortlist for higher recall@10): micro-F1 `-0.015` due to additional false positives.
- **ScienceQA single-label diagnostic**: Registered F2 reduced top-1 agreement (`B5` `28/54` = `51.9%` -> `B6` `21/54` = `38.9%`, `-12.96 pp`), confirming that F2 should not be claimed to transfer to single-label provider-tag classification.
- **Originality / lifecycle request-count contrast (`O8`)**: `D-EXACT` tied `G-PROV` (`143` vs `143` attempts on the 24-pair / 192-state panel); no distinctive call-count reduction over generic provenance was demonstrated.

---

## 5. Remaining Technical Limitations

- **VRAM contention and cold-start latency**: In the live Moodle pilot (8 GB laptop GPU), 3 of 6 requests failed when Ollama shared VRAM with F2 dense encoders or exceeded the 120 s plugin HTTP timeout. Pre-loading Ollama (`ALIGNMENT_OLLAMA_PRELOAD=1`) or separating encoder/LLM devices (`ALIGNMENT_F2_DEVICE=cpu`) is recommended for single-GPU hosts.
- **Quiz evidence demonstration**: The synthetic quiz question in P8 completed cleanly but abstained, leaving live quiz evidence unexercised.
- **PHPUnit execution on Windows**: The plugin's PHPUnit suite (`moodle-plugin/compalign/tests/`) was not re-run after the latest Windows consolidation because local Docker base-image blobs were corrupted; it should be run inside a clean `moodlehq/moodle-php-apache:8.3` container.
- **Process-level vs. container-level isolation**: The `20261213T012003Z` external confirmation used process-level separation rather than full no-network container isolation for the predictor.

---

## 6. Outstanding Scientific Questions and Next Recommended Experiments

1. **Second independent external provider (DBE-KT22)**: Acquire `KCs`, `Questions`, and `Question_KC_Relationships` (excluding `Transaction.csv`) from `doi:10.26193/6DZWOH` after human review of license terms.
2. **Pre-registered partial decoder and calibrated cardinality control**: Develop a calibrated abstention / cardinality rule strictly on development data, freeze it, and pre-register it alongside the partial decoder (`C1`) before evaluating on a fresh untouched provider (e.g., DBE-KT22).
3. **Human semantic evidence evaluation (deferred)**: Two independent educators rating the prepared 12-case calibration packet (weighted kappa) followed by a held-out blinded sample to assess pedagogical sufficiency of extracted quotes beyond exact string matching.
4. **Container-level predictor isolation and Moodle PHPUnit**: Re-run plugin PHPUnit + Behat suites in a clean Moodle dev container and restore container-level predictor isolation for the next external panel.
5. **Additional dataset access awaiting user/supervisor action**:
   - Manual download and terms acceptance for DBE-KT22 (`doi:10.26193/6DZWOH`) and DataShop E-learning 2022/2023.
   - Formal permission requests for SmartSTEM Chem 31A / AI4SoL if desired.

---

## 7. Key Source Files and Reproduction Commands

| Component | Primary Files | Verification Command |
|---|---|---|
| Core alignment & evidence validation | `src/moodle_competency/ollama_alignment.py`, `llm_validation.py`, `research_evidence_policies.py` | `pytest tests/test_ollama_alignment.py tests/test_llm_validation.py tests/test_research_evidence_policies.py` |
| Authorization locking & Stage-2 | `src/moodle_competency/lock_contract.py`, `locked_stage2.py`, `production_stage2.py` | `pytest tests/research/test_lock_contract.py tests/research/test_locked_policy_contract.py` |
| Corrected F2 runtime & rankers | `src/moodle_competency/f2_rank_features.py`, `f2_rankers.py`, `f2_runtime.py` | `pytest tests/research/test_f2_rank_features.py tests/research/test_f2_runtime.py` |
| Maintenance & provenance store | `src/aareco_maintenance/core.py`, `store.py`, `delta.py`, `service/maintenance_runtime.py` | `pytest tests/test_maintenance_runtime.py` |
| FastAPI alignment service | `service/main.py`, `service/alignment_adapter.py`, `service/config.py`, `service/readiness.py` | `pytest tests/service/` |
| Frozen baseline & scaling checks | `scripts/verify_frozen.py`, `scripts/scaling_checks.py` | `pytest tests/test_verify_frozen.py tests/test_core_result_regression.py && python scripts/scaling_checks.py` |
| Moodle plugin | `moodle-plugin/compalign/` | Run PHPUnit inside a Moodle 5.2+ dev container (`vendor/bin/phpunit local/compalign/tests`) |
