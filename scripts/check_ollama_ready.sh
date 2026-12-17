#!/usr/bin/env bash
# Quick readiness check for local Ollama experiments (WSL-safe).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

HOST="${OLLAMA_HOST:-}"
MODEL="${OLLAMA_MODEL:-qwen3.5:4b}"

if [[ -z "$HOST" ]]; then
  if grep -qiE 'microsoft|wsl' /proc/version 2>/dev/null; then
    GW="$(ip route show default 2>/dev/null | awk '/default/ {print $3; exit}')"
    HOST="http://${GW}:11434"
  else
    HOST="http://127.0.0.1:11434"
  fi
fi

HOST="${HOST%/}"
echo "OLLAMA_HOST=$HOST"
echo "OLLAMA_MODEL=$MODEL"

TAGS="$(curl -sS --connect-timeout 5 --max-time 15 "$HOST/api/tags")"
echo "$TAGS" | python3 -c "import sys,json; d=json.load(sys.stdin); print('models:', ', '.join(m['name'] for m in d.get('models',[])) or '(none)')"

python3 - <<PY
import json, urllib.request
host = "${HOST}"
model = "${MODEL}"
body = json.dumps({
  "model": model,
  "prompt": "Reply with exactly: READY",
  "stream": False,
  "options": {"temperature": 0, "num_predict": 8},
  "think": False,
}).encode()
req = urllib.request.Request(host + "/api/generate", data=body, headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=120) as resp:
    data = json.loads(resp.read())
text = (data.get("response") or "").strip()
print("smoke_response:", repr(text[:80]))
print("READY_FOR_EXPERIMENTS" if data.get("done") else "NOT_READY")
PY
