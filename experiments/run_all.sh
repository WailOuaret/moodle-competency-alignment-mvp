#!/usr/bin/env bash
# Portable Linux GPU server entry point for AARECO December 13 Experimental Reproduction.
#
# Usage:
#   Mode A (archived-result verification, no LLM inference):
#     bash experiments/run_all.sh --mode archived
#
#   Mode B (full reproduction with default qwen3.5:4b or any compatible LLM):
#     bash experiments/run_all.sh --mode full --model qwen3.5:4b --backend ollama --device cuda
#     bash experiments/run_all.sh --mode full --model llama3.1:8b --backend openai_compatible --host http://127.0.0.1:8000/v1

set -euo pipefail

MODE="archived"
MODEL="${AARECO_LLM_MODEL:-qwen3.5:4b}"
BACKEND="${AARECO_LLM_BACKEND:-ollama}"
HOST="${OLLAMA_HOST:-http://127.0.0.1:11434}"
DEVICE="${AARECO_DEVICE:-cuda}"
OUT_DIR="results/run_$(date -u +%Y%m%dT%H%M%SZ)"
LIMIT="0"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode) MODE="$2"; shift 2 ;;
    --model) MODEL="$2"; shift 2 ;;
    --backend) BACKEND="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --device) DEVICE="$2"; shift 2 ;;
    --out-dir) OUT_DIR="$2"; shift 2 ;;
    --limit) LIMIT="$2"; shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

PYTHON="${PYTHON:-python3}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

ARTIFACT="artifacts/f2/AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json"
if [[ ! -f "$ARTIFACT" && -f "models/f2/AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json" ]]; then
  ARTIFACT="models/f2/AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json"
fi

if [[ "$MODE" == "archived" ]]; then
  echo "[Mode A] Running archived-result reproduction and F2 parity verification..."
  "$PYTHON" experiments/evaluation/reproduce_tables.py \
    --artifact "$ARTIFACT" \
    --out-dir "$OUT_DIR" \
    --retrain-full-dev
  echo "[Mode A] Done. Outputs written to $OUT_DIR"
  exit 0
fi

echo "[Mode B] Running full experimental pipeline (model=$MODEL, backend=$BACKEND, device=$DEVICE)..."
mkdir -p "$OUT_DIR"

for panel in college_algebra elementary_algebra intro_statistics; do
  echo "[Mode B] OATutor panel: $panel"
  "$PYTHON" experiments/external_validation/run_oatutor_panel.py \
    --panel "$panel" \
    --mode full \
    --out-dir "$OUT_DIR/oatutor" \
    --backend "$BACKEND" \
    --host "$HOST" \
    --model "$MODEL" \
    --artifact "$ARTIFACT" \
    --device "$DEVICE" \
    --limit "$LIMIT"
done

if [[ -f "data/utc417/ITEMS.jsonl" ]]; then
  echo "[Mode B] UTC417 Joint generation (J_Q_1024)"
  "$PYTHON" experiments/joint_generation/run_joint.py \
    --data-dir data/utc417 \
    --out "$OUT_DIR/utc417_joint.jsonl" \
    --backend "$BACKEND" \
    --host "$HOST" \
    --model "$MODEL" \
    --limit "$LIMIT"

  echo "[Mode B] UTC417 Two-Stage generation (T_Q_512_512)"
  "$PYTHON" experiments/two_stage_generation/run_two_stage.py \
    --data-dir data/utc417 \
    --out "$OUT_DIR/utc417_twostage.jsonl" \
    --backend "$BACKEND" \
    --host "$HOST" \
    --model "$MODEL" \
    --limit "$LIMIT"
fi

if [[ -f "data/evidence_recovery/p6_cohort_76.jsonl" ]]; then
  echo "[Mode B] P6 Fixed-Authorization Evidence Recovery"
  "$PYTHON" experiments/evidence_recovery/run_recovery.py \
    --data-dir data/evidence_recovery \
    --mode full \
    --out "$OUT_DIR/p6_responses.jsonl" \
    --backend "$BACKEND" \
    --host "$HOST" \
    --model "$MODEL" \
    --limit "$LIMIT"
fi

echo "[Mode B] Complete. Outputs written to $OUT_DIR"
