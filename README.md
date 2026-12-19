# AARECO: A Two-Stage LLM-Based Framework for Evidence-Grounded Alignment of Learning Resources to Competencies

## Overview

Aligning heterogeneous learning resources (course pages, lecture documents, assignments, and quiz items) to structured competency frameworks is a recurring task in university curriculum management and learning management systems (LMS). Automated tagging approaches often produce unverified competency labels that educators cannot easily audit or trust.

**AARECO** is a research framework and Moodle-native prototype for evidence-grounded competency alignment. It separates candidate retrieval, constrained competency selection, source-grounded textual evidence extraction, deterministic validation, optional precision filtering, and teacher review into auditable stages. Within Moodle, the companion plugin (`local_compalign`) sends extracted course resources to a local Python FastAPI service, displays competency proposals alongside exact contiguous quotes from the resource text, tracks content staleness across edits, and records append-only teacher review decisions without mutating official Moodle competency tables unless writeback is explicitly enabled.

---

## Method

The implemented alignment and maintenance pipeline proceeds through seven stages:

1. **Candidate retrieval**: Normalizes resource text into fragments and retrieves a top-\(K\) shortlist of candidate competencies from the target framework using lexical (BM25 / TF-IDF) and/or dense (`BAAI/bge-m3`, `intfloat/multilingual-e5-base`) rankers (`src/moodle_competency/retrieval.py`, `f2_rankers.py`).
2. **Competency selection**: Prompts a local open-weight language model (primarily `qwen3.5:4b` via Ollama, `temperature=0`) constrained to the retrieved shortlist (`src/moodle_competency/ollama_alignment.py`).
3. **Authorization and identifier locking**: Locks the authorized competency identifier set so downstream evidence extraction or refresh operations cannot silently add or substitute out-of-scope competencies (`src/moodle_competency/lock_contract.py`, `locked_stage2.py`, `production_stage2.py`).
4. **Evidence extraction**: Extracts contiguous verbatim quotes from the source fragment supporting each authorized competency.
5. **Source validation**: Deterministically checks that every competency identifier belongs to the allowed shortlist/authorized set and that every quote is an exact substring of the normalized source text, with optional corrected F2 precision filtering (`AARECO_F2_SCORE_BY_COMPETENCY_ID_V1`, removal-only) and sequential immediate-child graph filtering (`src/moodle_competency/llm_validation.py`, `research_evidence_policies.py`, `f2_runtime.py`).
6. **Evidence regeneration**: When a resource is edited or an authorized link lacks valid evidence, targeted refresh regenerates only the missing or stale evidence while preserving previously valid records (`src/aareco_maintenance/core.py`, `delta.py`).
7. **Teacher review and decision recording**: Persists versioned, HMAC-signed provenance records in SQLite (`src/aareco_maintenance/store.py`, `service/maintenance_runtime.py`) and exposes append-only accept/reject teacher review workflows in Moodle (`moodle-plugin/compalign/`).

```
Learning Resource (Moodle / Local File)
        |
        v
[1] Fragmentation & Candidate Retrieval (BM25 / TF-IDF / BGE-M3 / E5)
        |
        v
[2] Constrained LLM Selection (Local Ollama: qwen3.5:4b)
        |
        v
[3] Authorization & Competency Identifier Locking
        |
        v
[4] Source-Grounded Evidence Extraction  <--[6] Targeted Refresh (missing/stale only)
        |
        v
[5] Exact Substring Validation + Optional Corrected F2 Filter + Graph Rule
        |
        v
[7] Signed Versioned Ledger (SQLite) & Moodle Teacher Review (local_compalign)
```

---

## Repository Structure

| Directory / File | Purpose |
|---|---|
| `src/moodle_competency/` | Core Python library: ingestion, fragmentation, retrieval, Ollama/Gemini alignment, exact evidence validation, lock contract, locked Stage-2 extraction, corrected F2 rank features/rankers/runtime, graph checks, and evaluation metrics. |
| `src/aareco_maintenance/` | Persistent lifecycle and maintenance engine: versioned association store (SQLite with HMAC signing), delta staleness detection, and generic provenance comparator. |
| `service/` | FastAPI HTTP alignment and maintenance service (`main.py`, `alignment_adapter.py`, `maintenance_runtime.py`, `readiness.py`, document extractors for PDF/DOCX/PPTX). |
| `moodle-plugin/compalign/` | Moodle 5.2+ plugin (`local_compalign`) providing resource extraction, asynchronous analysis management, teacher review UI, staleness checks, and writeback guards. |
| `deploy/pilot/` | Docker Compose stack, Nginx templates, and provisioning scripts for an isolated Moodle + alignment service pilot. |
| `scripts/` | Numbered MVP pipeline scripts (`01_`–`35_`), frozen-data verifier (`verify_frozen.py`), Ollama readiness check, and deterministic scaling checks (`scaling_checks.py`). |
| `experiments/` | Portable December 13 experimental scripts (`joint_generation/`, `two_stage_generation/`, `evidence_recovery/`, `f2_filtering/`, `external_validation/`, `evaluation/`), verbatim scientific prompts (`prompts/`), configurations (`configs/`), and Linux GPU runner (`run_all.sh`). |
| `artifacts/f2/` | Frozen corrected ID-keyed F2 precision filter (`AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json`, SHA-256 `cd1f9465...`) and model lock metadata. |
| `results/` | Curated public-safe aggregate result tables (`results/summary/`) and benchmark figures (`results/figures/benchmarks/`). |
| `configs/` | Selected competency framework IDs and configuration lists. |
| `data/` | Tracked MVP corpus fixtures, OATutor CC BY 4.0 panels & archived predictions (`data/splits/`), non-text UTC417/P6 split locks, and acquisition scripts (`data/acquisition/`). Restricted UTC text is excluded from public GitHub. |
| `tests/` | Unit, service, maintenance, and research-contract test suites (`pytest`). |
| `docs/` | Technical architecture guides, deployment runbooks, and `docs/RESEARCH_STATUS.md`. |
| `app.py`, `app/`, `pages/` | Local Streamlit interface for inspecting corpus fragments, evidence, and teacher reviews. |

---

## Installation

### Prerequisites

- **Python**: 3.10–3.12 (verified on Python 3.12.10 on Windows and Linux).
- **Local LLM runtime**: [Ollama](https://ollama.com/) for local open-weight inference (`qwen3.5:4b`; optionally `gemma3:4b` for RQ-E verification).
- **GPU (recommended for F2 dense encoders)**: CUDA-capable GPU with PyTorch, or CPU fallback via `ALIGNMENT_F2_DEVICE=cpu`.
- **Moodle pilot (optional)**: Docker and Docker Compose (Moodle 5.2+ with PHP 8.3).

### 1. Clone and create a virtual environment

**Linux / macOS:**
```bash
git clone https://github.com/WailOuaret/moodle-competency-alignment-mvp.git
cd moodle-competency-alignment-mvp
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt -r requirements-service.txt
pip install -e . --no-deps
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/WailOuaret/moodle-competency-alignment-mvp.git
cd moodle-competency-alignment-mvp
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt -r requirements-service.txt
pip install -e . --no-deps
```

### 2. Install local LLM and optional dense embedding models

Install Ollama and pull the primary local model:
```bash
ollama pull qwen3.5:4b
# Optional auxiliary verifier used in RQ-E:
ollama pull gemma3:4b
```

If you plan to run the corrected F2 dense ranker suite (`src/moodle_competency/f2_rankers.py`), install PyTorch (`torch`), `sentence-transformers`, and `transformers` appropriate for your CUDA/CPU platform, and configure `ALIGNMENT_F2_MODELS_ROOT` to a local Hugging Face cache containing `BAAI/bge-m3` and `intfloat/multilingual-e5-base`.

### 3. Configure environment variables

Copy `.env.example` to `.env` and set a local bearer token (`>= 16` characters):

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Set `ALIGNMENT_SERVICE_TOKEN` in `.env` (and `ALIGNMENT_BACKEND=ollama`, `ALIGNMENT_MODEL=qwen3.5:4b`, `OLLAMA_HOST=http://127.0.0.1:11434`). Never commit `.env`.

### 4. Start the FastAPI backend

```bash
uvicorn service.main:app --host 127.0.0.1 --port 8000
```

Verify liveness and readiness:
```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
```

### 5. Moodle plugin installation and pilot configuration

- **Existing Moodle 5.2+ site**: Copy `moodle-plugin/compalign` to `<moodle_root>/local/compalign`, visit Site Administration -> Notifications to run database installation (`db/install.xml`), and configure the service URL and bearer token under *Site administration -> Plugins -> Local plugins -> Competency alignment*.
- **Isolated Docker pilot**: Follow `deploy/pilot/README.md` (`deploy/pilot/scripts/init-env.sh` followed by `deploy/pilot/scripts/compose.sh up -d --build`).

---

## Running the Framework

The snippet below demonstrates a complete, deterministic alignment request against the FastAPI service using the built-in `mock` backend (switch `ALIGNMENT_BACKEND=ollama` to run against local `qwen3.5:4b`):

```python
import os
from fastapi.testclient import TestClient

os.environ["ALIGNMENT_SERVICE_TOKEN"] = "local-dev-token-minimum-16-chars"
os.environ["ALIGNMENT_BACKEND"] = "mock"

from service.main import create_app

client = TestClient(create_app())
headers = {"Authorization": "Bearer local-dev-token-minimum-16-chars"}

payload = {
    "schema_version": "1.0",
    "resource": {
        "resource_id": "page-1",
        "resource_type": "page",
        "title": "Relational Databases and SQL",
        "text": "Students write SQL SELECT queries with JOIN clauses to normalize relational schemas.",
    },
    "competencies": [
        {
            "idnumber": "C_SQL",
            "shortname": "Relational querying",
            "description_text": "Write SQL queries and joins over normalized relational databases.",
            "framework_idnumber": "DEMO_FW",
        },
        {
            "idnumber": "C_UI",
            "shortname": "Interface design",
            "description_text": "Design accessible web user interfaces.",
            "framework_idnumber": "DEMO_FW",
        },
    ],
    "config": {"top_k": 5},
}

response = client.post("/v1/analyses", json=payload, headers=headers)
print(response.status_code, response.json()["status"], response.json()["manifest"]["backend"])
for item in response.json()["suggestions"]:
    print(item["competency_idnumber"], item["evidence"])
```

---

## Reproducing Experiments

See [`experiments/README.md`](experiments/README.md) for the exact December 13 PDF section and unnumbered table mapping, environment pins, checkpoint isolation rules, and Mode B fresh-inference commands (Ollama or OpenAI-compatible endpoints).

```bash
# 1. Mode A — Archived-result reproduction (zero LLM calls, ~3 seconds):
#    Verifies the frozen F2 SHA-256, parity checks, all 3 OATutor panels,
#    ScienceQA diagnostic, and OATutor 20-transition revision control.
#    Automatically reproduces UTC417 and P6 tables when authorized data/utc417/
#    and data/evidence_recovery/ are present (supervisor ZIP).
bash experiments/run_all.sh

# 2. Mode B — Fresh external validation with a local Ollama or OpenAI-compatible LLM:
python3 experiments/external_validation/run_oatutor_panel.py \
  --panel college_algebra --mode full --model qwen3.5:4b --out-dir results/run_oatutor_ca

# 3. Verify frozen F2 model artifact & contract tests:
python3 experiments/f2_filtering/train_and_eval_f2.py --verify-artifact
pytest tests/research/test_f2_artifact_parity.py tests/research/test_f2_rank_features.py tests/research/test_f2_runtime.py tests/research/test_lock_contract.py tests/research/test_locked_policy_contract.py tests/research/test_reproducibility_contracts.py -v

# 4. Run full repository test suite & deterministic MVP checks:
pytest -q
python scripts/scaling_checks.py
```

*Data boundary note*: This public GitHub repository contains all shareable code, verbatim experimental prompts, the frozen F2 JSON artifact (`artifacts/f2/`), non-text split locks (`data/splits/`), and CC BY 4.0 OATutor panels. Restricted institutional UTC educational text and annotations (`data/utc417/`, `data/evidence_recovery/`) are excluded from public GitHub and must be obtained through the authorized supervisor package (`AARECO_Experimental_Reproduction_Dec13.zip`).

---

## Experimental Results

Verified aggregate results from the December 2026 campaigns (see `results/summary/` and `docs/RESEARCH_STATUS.md` for confidence intervals and full conditions):

### Internal Development: UTC417 Grouped OOF (417 items, 23 duplicate-merged groups)

| Arm / Method | TP | FP | FN | Precision | Recall | Micro-F1 | Scope |
|---|---:|---:|---:|---:|---:|---:|---|
| `B-LBG-C` matched baseline (unfiltered) | 269 | 449 | 76 | 0.375 | 0.780 | 0.5061 | Internal dev |
| `B-LBG-C` + historical legacy F2 (rank/score join defect) | 255 | 225 | 90 | 0.531 | 0.739 | 0.6182 | Legacy audit only (superseded) |
| `B-LBG-C` + **corrected ID-keyed F2** (`threshold=0.40`) | 259 | 255 | 86 | 0.504 | 0.751 | **0.6030** | Verified internal dev (`+0.0969` vs baseline) |

*Note: The historical `0.6181818` figure had a rank/score join defect and is preserved strictly for auditability. The verified corrected F2 internal score is `0.6030268`. Neither is an external or deployed score.*

### Untouched External Confirmation: OATutor Courses (`20261213T012003Z`, `qwen3.5:4b`)

| Course (Items / Lesson Clusters) | `B4` Lexical + LLM | `B5` Dense + LLM | `B6` = `B5` + Frozen F2 | Primary Contrast (`B6 - B5`, 95% CI) | Best One-ID Retrieval (No LLM) |
|---|---:|---:|---:|---|---:|
| Elementary Algebra (200 / 71) | 0.5378 | 0.5495 | **0.5947** | **`+0.0453 [+0.0253, +0.0672]`** (`p < 0.001`) | E5 top-1: `0.6420` |
| Introductory Statistics (150 / 59) | **0.3722** | 0.2706 | 0.3168 | **`+0.0463 [+0.0225, +0.0688]`** (`p < 0.001`) | TF-IDF top-1: `0.4201` |

*Limitations: Frozen corrected F2 reliably improves its own LLM parent (`B5`) by ~`+0.045` micro-F1 on both untouched courses by removing provider-untagged acceptances. However, `B6` is not shown to beat lexical `B4`, and simple one-ID retrieval rules (which provide no textual evidence) achieve higher provider-tag F1 because LLM arms over-select relative to ~1 tag/item. On the single-label ScienceQA diagnostic (`54` Windows items), F2 reduced top-1 agreement (`51.9% -> 38.9%`).*

### Fixed-Authorization Evidence Recovery (P6, 76 UTC Fragments, 101 Authorized Links)

| Arm | Evidenced Authorized Links | Previously Valid Lost | Missing Recovered | Unauthorized Additions | LLM Calls |
|---|---:|---:|---:|---:|---:|
| Joint regeneration, no lock (`J`) | — | — | — | 11 | 76 |
| Joint + identical post-hoc lock (`J_L`) | 28 | 36 | 4 | 0 | 76 |
| Full locked Stage-2 extraction (`T`) | 63 | 13 | 16 | 0 | 76 |
| **Targeted refresh of missing only (`R`)** | **78** | **0** | **18** | **0** | **38** |

---

## Current Research Status

- **Implemented**: Core alignment library, local Ollama integration, lock contract and Stage-2 evidence extraction, corrected ID-keyed F2 runtime (`shadow` mode), signed SQLite maintenance ledger, FastAPI service with PDF/DOCX/PPTX extractors, and Moodle 5.2+ `local_compalign` plugin.
- **Completed experiments**: UTC417 F2 correction & verification, OATutor College Algebra error diagnosis & development (`C1`/`C2`/`C3` negative findings), untouched OATutor Elementary Algebra and Introductory Statistics confirmation (`20261213T012003Z`), P6 fixed-authorization targeted evidence recovery, exploratory RQ-E/RQ-Q, and live Windows Moodle pilot verification (P8).
- **Supported findings**: Replicated precision gain of frozen corrected F2 over its LLM parent (`B6 - B5`), evidence-validity vs. abstention trade-off, and zero-loss targeted evidence recovery under fixed authorization.
- **Incomplete / deferred**: Blinded human semantic evaluation of evidence quality (deferred), second independent external provider (e.g., DBE-KT22), pre-registered partial decoder + calibrated cardinality control, container-level predictor isolation, and Moodle PHPUnit execution inside a clean PHP 8.3 container.

For full details and exact next steps, see [`docs/RESEARCH_STATUS.md`](docs/RESEARCH_STATUS.md).

---

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for branch conventions, testing instructions, and scientific/privacy guidelines.

---

## Authors and Acknowledgments

- **Author / Implementation**: Wail Ouaret
- **Academic Supervisors**: Ngoc Luyen Le, Marie-Hélène Abel
- **Institutional Affiliation**: Université de Technologie de Compiègne (UTC) / Heudiasyc, in collaboration with ENSIA

*Author order and formal institutional attribution remain subject to supervisor approval.*
