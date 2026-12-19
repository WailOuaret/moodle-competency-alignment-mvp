"""Portable LLM inference client for Mode B experimental reproduction and new-LLM evaluation.

Supports:
  1. Local or remote Ollama server (--backend ollama, default host OLLAMA_HOST or http://127.0.0.1:11434)
  2. OpenAI-compatible GPU servers such as vLLM / TGI / SGLang (--backend openai_compatible --api-base http://host:port/v1)

Includes durable JSONL checkpointing and resumption so expensive GPU runs can be resumed cleanly.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def load_checkpoint(path: Path) -> dict[str, dict[str, Any]]:
    done: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        key = row.get("checkpoint_key") or f"{row.get('arm', '')}|{row.get('item_id', '')}"
        done[key] = row
    return done


def append_checkpoint(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


class PortableLLMClient:
    def __init__(
        self,
        *,
        backend: str = "ollama",
        model: str = "qwen3.5:4b",
        host: str | None = None,
        api_key: str | None = None,
        timeout: int = 300,
    ):
        self.backend = backend
        self.model = model
        self.timeout = timeout
        if backend == "ollama":
            self.base_url = (host or os.getenv("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
        elif backend == "openai_compatible":
            self.base_url = (host or os.getenv("OPENAI_BASE_URL") or "http://127.0.0.1:8000/v1").rstrip("/")
        else:
            raise ValueError(f"Unsupported backend: {backend!r} (choose 'ollama' or 'openai_compatible')")
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        seed: int = 17,
        num_ctx: int = 8192,
        num_predict: int = 600,
        think: bool = False,
        keep_alive: str | int = "15m",
    ) -> dict[str, Any]:
        started = time.monotonic()
        if self.backend == "ollama":
            payload: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "stream": False,
                "think": think,
                "keep_alive": keep_alive,
                "options": {
                    "temperature": temperature,
                    "seed": seed,
                    "num_ctx": num_ctx,
                    "num_predict": num_predict,
                    "top_p": 1,
                    "top_k": 20,
                    "repeat_penalty": 1.0,
                },
            }
            if schema is not None:
                payload["format"] = schema
            url = f"{self.base_url}/api/chat"
            headers = {"Content-Type": "application/json"}
        else:
            payload = {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": num_predict,
                "seed": seed,
            }
            if schema is not None:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "aareco_output", "schema": schema, "strict": True},
                }
            url = f"{self.base_url}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["Authorization"] = f"Bearer {self.api_key}"

        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            elapsed_s = round(time.monotonic() - started, 3)
            if self.backend == "ollama":
                content = raw.get("message", {}).get("content", "")
                prompt_tokens = raw.get("prompt_eval_count")
                output_tokens = raw.get("eval_count")
            else:
                content = raw["choices"][0]["message"]["content"]
                usage = raw.get("usage") or {}
                prompt_tokens = usage.get("prompt_tokens")
                output_tokens = usage.get("completion_tokens")
            return {
                "status": "SUCCEEDED",
                "content": content,
                "elapsed_s": elapsed_s,
                "prompt_tokens": prompt_tokens,
                "output_tokens": output_tokens,
                "error": None,
            }
        except urllib.error.HTTPError as exc:
            return {
                "status": "HTTP_ERROR",
                "content": None,
                "elapsed_s": round(time.monotonic() - started, 3),
                "prompt_tokens": None,
                "output_tokens": None,
                "error": f"HTTP {exc.code}: {exc.reason}",
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "TRANSPORT_ERROR",
                "content": None,
                "elapsed_s": round(time.monotonic() - started, 3),
                "prompt_tokens": None,
                "output_tokens": None,
                "error": f"{type(exc).__name__}: {exc}",
            }
