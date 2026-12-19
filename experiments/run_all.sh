#!/usr/bin/env bash
set -euo pipefail

# AARECO December 13 Research Update — Mode A One-Command Reproduction
# Reproduces all archived tables, diagnostics, and frozen F2 verification
# with zero LLM inference calls.

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
  PYTHON_BIN="python"
fi

echo "[1/3] Verifying frozen corrected F2 artifact (SHA-256 + deterministic parity)..."
"${PYTHON_BIN}" experiments/f2_filtering/train_and_eval_f2.py --verify-artifact

echo "[2/3] Reproducing archived December 13 report tables and diagnostics (Mode A)..."
"${PYTHON_BIN}" experiments/evaluation/reproduce_tables.py --out-dir results/reproduced_archived

echo "[3/3] Running reproducibility and F2 contract tests..."
"${PYTHON_BIN}" -m pytest -q tests/research/test_f2_artifact_parity.py tests/research/test_f2_rank_features.py tests/research/test_lock_contract.py tests/research/test_locked_policy_contract.py tests/research/test_reproducibility_contracts.py

echo "Mode A reproduction completed successfully."
