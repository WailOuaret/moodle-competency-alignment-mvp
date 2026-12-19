# Datasets, Splits, and Acquisition Guide

This directory separates **publicly redistributable datasets and split definitions** (tracked in GitHub) from **restricted institutional datasets** (distributed only through authorized UTC supervisor channels in `AARECO_Experimental_Reproduction_Dec13.zip`).

## 1. Publicly Tracked Files in GitHub

| Path | Dataset / Scope | License | Contents |
|---|---|---|---|
| `data/splits/utc417_fold_locks.json` | UTC417 5-fold `GroupKFold` splits & 23 merged course groups | Non-text metadata only | Course-group fold assignments and lock hashes; contains zero educational resource text or annotations. |
| `data/splits/p6_protocol_lock.json` | P6 76-fragment evidence recovery cohort | Non-text metadata only | Exact Stratum A (38 IDs) and Stratum B (38 IDs) fragment identifiers; contains zero resource text. |
| `data/splits/oatutor_college_algebra/` | OATutor College Algebra (125 steps, 54 lesson clusters, 268 skills) | CC BY 4.0 (OpenStax / [OATutor-Content](https://github.com/CAHLR/OATutor-Content), commit `5693acd`) | Locked `items.jsonl`, `catalogue.jsonl`, `refs.jsonl`, `prediction_lock.json`, archived rankings, and archived `B4`/`B5`/`B6` predictions (`20261212T202017Z`). |
| `data/splits/oatutor_elementary_algebra/` | OATutor Elementary Algebra (200 steps, 71 lesson clusters) | CC BY 4.0 (OATutor-Content `5693acd`) | Locked `items.jsonl`, `catalogue.jsonl`, `refs.jsonl`, `prediction_lock.json`, archived `B4`/`B5`/`B6` predictions, and top-1 baselines (`20261213T012003Z`). |
| `data/splits/oatutor_intro_statistics/` | OATutor Introductory Statistics (150 steps, 59 lesson clusters) | CC BY 4.0 (OATutor-Content `5693acd`) | Locked `items.jsonl`, `catalogue.jsonl`, `refs.jsonl`, `prediction_lock.json`, archived `B4`/`B5`/`B6` predictions, and top-1 baselines (`20261213T012003Z`). |
| `data/splits/oatutor_revision_control/` | OATutor public git-history revision audit & 20-transition control | CC BY 4.0 (OATutor-Content `5693acd`) | `METRICS_REVISION_EVENTS.csv` (`R0..R8`), `REVISION_PANEL_LOCK.json`, and `REVISION_INVENTORY_SUMMARY.json` (3,132 commits). |
| `data/splits/scienceqa_diagnostic/` | ScienceQA 54-item Windows continuation diagnostic summary | CC BY-NC-SA 4.0 metadata/metrics | `METRICS_BY_TASK.csv` and `SCIENCEQA_ACQUISITION_MANIFEST.json`. |
| `data/acquisition/build_oatutor_panels.py` | OATutor panel reconstruction script | Repository license | Deterministically reconstructs OATutor panels from a local clone of `OATutor-Content` at commit `5693acd191b94f35bfc59d7a2f4fd89cce63f32b`. |
| `data/processed/`, `data/gold/` | MVP Moodle regression fixtures | Repository license | Small synthetic/MVP regression fixtures used by unit tests. |

## 2. Restricted Institutional Datasets (Excluded from Public GitHub)

The following datasets contain restricted UTC institutional curriculum text or annotations and are **excluded from the public GitHub repository**. They are included in the authorized supervisor archive `AARECO_Experimental_Reproduction_Dec13.zip`:

- **`data/utc417/`** (417 fragments, 22 UTC competencies, 345 positive links, 23 duplicate-merged groups):
  - `items.jsonl`, `ontology.json`, `references.json`
  - `archived_J_Q_1024.jsonl`, `archived_T_Q_512_512.jsonl`, `archived_utc417_recovery.json`
  - `f2_inputs/` (`PREDICTOR_ITEMS.jsonl`, `RANKINGS_BILINGUAL.jsonl`, `ONTOLOGY.json`, `REFERENCES.scoring_only.json`, `SOURCE_GRAPH_LEDGER.jsonl`, `PREDICTIONS.jsonl`, `MATCHED_FILTERED_RECORDS.jsonl`)
- **`data/evidence_recovery/`** (P6 fixed-authorization 76-fragment / 101-link cohort):
  - `p6_fragments.jsonl`
  - `p6_archived_calls.jsonl`
  - `p6_archived_results.json`

To run UTC417 or P6 reproduction from a GitHub clone on an authorized machine, copy `data/utc417/` and `data/evidence_recovery/` from `AARECO_Experimental_Reproduction_Dec13.zip` into `data/` (both paths are gitignored).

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

## 4. Other Datasets Referenced in December 13 Report Sec. 3 (*Other datasets investigated*)

- **ScienceQA**: Public dataset (`derek-thomas/ScienceQA`). Single string skill label only; retained as a single-label diagnostic (`results/summary/additional_diagnostics_and_lifecycle.csv`, `data/splits/scienceqa_diagnostic/`).
- **Fishtank / MathFish / UniSkill**: Historical exposed development panels or pairwise matching tasks; archived results preserved as non-external diagnostics.
- **DBE-KT22**: University database questions (`doi:10.26193/6DZWOH`). Requires manual external acquisition from Australian Data Archive and annotation verification.
- **SmartSTEM**: 98 chemistry exam questions. Requires formal reuse permission before acquisition.
