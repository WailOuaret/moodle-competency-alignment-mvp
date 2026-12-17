# Contributing to AARECO

This repository hosts the AARECO research codebase, FastAPI alignment service, Moodle plugin (`local_compalign`), and reproducibility assets for collaborative academic development.

## Branching Workflow

1. Create a descriptive feature or experiment branch from `main`:
   ```bash
   git checkout main
   git pull origin main
   git checkout -b feat/<short-topic>
   ```
2. Keep commits focused and logically separated (core library, service, plugin, experiments, documentation).
3. Open a pull request against `main` with a brief description of the change, affected modules, and test results. Do not force-push shared branches.

## Running Tests

Install the development and service dependencies in a virtual environment (see `README.md`), then run the Python test suite:

```bash
pytest -q
```

Targeted suites:
- Core and research invariants: `pytest tests/research/`
- FastAPI service and document extraction: `pytest tests/service/`
- Maintenance engine and signed ledger: `pytest tests/test_maintenance_runtime.py`
- Frozen MVP baseline regression: `pytest tests/test_verify_frozen.py tests/test_core_result_regression.py`

For the Moodle plugin (`moodle-plugin/compalign/`), verify PHP syntax (`php -l`) and run Moodle PHPUnit tests inside a Moodle 5.2+ test container before merging plugin changes.

## Scientific Integrity and Privacy Rules

- **Never commit secrets or credentials**: `.env`, API keys, Moodle tokens, database passwords, and signing keys (`maintenance_key*.private.txt`) must remain local and untracked.
- **Never commit restricted datasets or raw private text**: Institutional corpora (e.g., UTC417), third-party datasets without redistribution permission, and raw student/teacher records must stay outside Git.
- **Preserve historical vs. corrected metrics**: Do not overwrite or conflate the historical legacy F2 metric (`0.6181818`) with the corrected ID-keyed F2 metric (`0.6030268`).
- **Pre-register external evaluations**: Lock protocol definitions, item panels, and prediction hashes before inspecting external reference labels. Never tune thresholds or models on external test outcomes.
- **No fabricated results**: Report negative findings, abstentions, transport failures, and unverified gates explicitly.
