# Datasets, Splits, and Acquisition Guide

This directory separates **publicly redistributable datasets and split definitions** (tracked in GitHub) from **restricted institutional datasets** (distributed only through authorized UTC supervisor channels, such as `AARECO_Experimental_Reproduction_Dec13.zip`).

## 1. Publicly Tracked Files in GitHub

| Path | Dataset / Scope | License | Contents |
|---|---|---|---|
| `data/splits/utc417_fold_locks.json` | UTC417 5-fold `GroupKFold` splits & 23 merged course groups | Non-text metadata only | Course-group fold assignments (`AI09`, `LO17`, etc.) and lock hashes; contains zero educational resource text or annotations. |
| `data/splits/p6_protocol_lock.json` | P6 76-fragment evidence recovery cohort | Non-text metadata only | Exact Stratum A (38 IDs) and Stratum B (38 IDs) fragment identifiers; contains zero resource text. |
| `data/splits/oatutor_college_algebra/` | OATutor College Algebra (125 steps, 54 lesson clusters, 268 skills) | CC BY 4.0 (OpenStax / [OATutor-Content](https://github.com/CAHLR/OATutor-Content), pinned commit `5693acd`) | Locked `items.jsonl`, `catalogue.jsonl`, `refs.jsonl`, `prediction_lock.json`, archived rankings (`B0–B5`), and archived `B4`/`B5`/`B6` predictions (`20261212T202017Z`). |
| `data/splits/oatutor_elementary_algebra/` | OATutor Elementary Algebra (200 steps, 71 lesson clusters, untouched primary) | CC BY 4.0 (OATutor-Content `5693acd`) | Locked `items.jsonl`, `catalogue.jsonl`, `refs.jsonl`, `prediction_lock.json`, archived `B4`/`B5`/`B6` predictions, and top-1 retrieval baselines (`20261213T012003Z`). |
| `data/splits/oatutor_intro_statistics/` | OATutor Introductory Statistics (150 steps, 59 lesson clusters, untouched secondary) | CC BY 4.0 (OATutor-Content `5693acd`) | Locked `items.jsonl`, `catalogue.jsonl`, `refs.jsonl`, `prediction_lock.json`, archived `B4`/`B5`/`B6` predictions, and top-1 retrieval baselines (`20261213T012003Z`). |
| `data/acquisition/build_oatutor_panels.py` | OATutor panel reconstruction script | Repository license | Deterministically reconstructs OATutor panels from a local clone of `OATutor-Content` at commit `5693acd191b94f35bfc59d7a2f4fd89cce63f32b`. |
| `data/processed/`, `data/gold/` | MVP Moodle regression subset | Repository license | Small synthetic/MVP regression fixtures used by unit tests. |

## 2. Restricted Institutional Datasets (Excluded from Public GitHub)

The following datasets contain restricted UTC institutional curriculum text or annotations and are **excluded from the public GitHub repository**. They are included in the authorized supervisor archive `AARECO_Experimental_Reproduction_Dec13.zip` under `data/utc417/` and `data/evidence_recovery/`:

- **`data/utc417/`** (417 fragments, 22 UTC competencies, 345 positive links, 23 duplicate-merged groups):
  - `items.jsonl`, `ontology.json`, `references.json`
  - `rankings_bilingual.jsonl`, `rankings_plain.jsonl`, `source_graph_ledger.jsonl`
  - `p123_predictions.jsonl`, `p123_matched_filtered_records.jsonl`, `p123_legacy_oof_scores.jsonl`
  - `joint_j_q_1024.jsonl`, `twostage_t_q_512_512.jsonl`, `recovery_replay_predictions.json`
- **`data/evidence_recovery/`** (P6 fixed-authorization 76-fragment / 101-link cohort):
  - `p6_cohort_76.jsonl` (76 fragments, 101 fixed `S1` associations, initial `E0` accepted evidence, H1 top-5 candidates, and reference labels)
  - `p6_archived_responses.jsonl` (archived `J`, `T`, `R` model responses)

To run UTC417 or P6 reproduction from a GitHub clone on the UTC GPU server, copy `data/utc417/` and `data/evidence_recovery/` from `AARECO_Experimental_Reproduction_Dec13.zip` into the repository's `data/` directory (both paths remain gitignored).

## 3. Reconstructing OATutor Panels from Upstream

```bash
git clone https://github.com/CAHLR/OATutor-Content.git /tmp/oatutor_content
git -C /tmp/oatutor_content checkout 5693acd191b94f35bfc59d7a2f4fd89cce63f32b
python data/acquisition/build_oatutor_panels.py \
  --oatutor-repo /tmp/oatutor_content \
  --panel-name CONF_EA \
  --course "OpenStax: Elementary Algebra" \
  --n-items 200 --seed 20261213 \
  --out-dir /tmp/oatutor_rebuilt
```

## 4. Other External Datasets Referenced in Table 6

- **ScienceQA**: Public Parquet dataset from Hugging Face (`derek-thomas/ScienceQA`). Single string skill label only; retained solely as a single-label diagnostic.
- **DBE-KT22**: University database questions with knowledge-component links (`doi:10.26193/6DZWOH`). Requires manual download from Dataverse after accepting license terms (`KCs.csv`, `Questions.csv`, `Question_KC_Relationships.csv` only; exclude `Transaction.csv`).
- **SmartSTEM Chem 31A**: Requires formal reuse permission from the authors before acquisition.
- **Fishtank / MathFish / UniSkill**: Historical exposed development panels; not independent external confirmation.
