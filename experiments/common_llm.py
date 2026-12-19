"""Unified HTTP client, locked checkpoint isolation, and circuit breaker for Mode B runs.

Supports local Ollama (/api/chat, /api/tags) and OpenAI-compatible endpoints
(/v1/chat/completions) for fresh-inference reproduction across UTC417, P6, and
OATutor panels.

Key guarantees:
1. Checkpoint isolation: every JSONL checkpoint is bound to a paired
   `<checkpoint>.run_lock.json` containing model, resolved model_digest,
   backend, prompt_hashes, dataset_id, dataset_sha256, retrieval_config,
   and generation_params. Incompatible reuse raises `CheckpointIncompatibleError`.
2. Consistent telemetry: every call records raw_response, content, status,
   done_reason, prompt_tokens, output_tokens, elapsed_s, error, model_digest,
   and UTC timestamp.
3. Transport circuit breaker: consecutive transport/HTTP failures abort early
   instead of burning through hundreds of failing requests.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class CheckpointIncompatibleError(RuntimeError):
    """Raised when an existing checkpoint does not match the current locked run config."""


class TransportCircuitBreakerError(RuntimeError):
    """Raised when consecutive transport/HTTP failures hit the configured threshold."""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class LLMResponse:
    content: str
    raw_response: dict[str, Any] | None
    status: str  # "OK" | "TRANSPORT_ERROR"
    done_reason: str | None
    prompt_tokens: int
    output_tokens: int
    elapsed_s: float
    total_duration_ns: int | None
    eval_duration_ns: int | None
    error: str | None
    model: str
    model_digest: str | None
    timestamp_utc: str

    def to_telemetry_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "done_reason": self.done_reason,
            "prompt_tokens": self.prompt_tokens,
            "output_tokens": self.output_tokens,
            "elapsed_s": round(self.elapsed_s, 4),
            "total_duration_ns": self.total_duration_ns,
            "eval_duration_ns": self.eval_duration_ns,
            "error": self.error,
            "model": self.model,
            "model_digest": self.model_digest,
            "timestamp_utc": self.timestamp_utc,
            "content": self.content,
            "raw_response": self.raw_response,
        }


def normalize_host_url(host: str | None, default: str = "http://127.0.0.1:11434") -> str:
    """Normalize client base URLs (handles OLLAMA_HOST values like '0.0.0.0:11434')."""
    raw = (host or "").strip()
    if not raw:
        return default
    if "://" not in raw:
        raw = f"http://{raw}"
    raw = raw.replace("://0.0.0.0:", "://127.0.0.1:").replace("://[::]:", "://127.0.0.1:")
    if raw.endswith("://0.0.0.0") or raw.endswith("://[::]"):
        raw = raw.rsplit("://", 1)[0] + "://127.0.0.1:11434"
    return raw.rstrip("/")


def resolve_ollama_model_digest(host: str, model: str, timeout_s: int = 15) -> str | None:
    """Query Ollama /api/tags and return the installed digest for `model`, or None."""
    url = f"{normalize_host_url(host)}/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for entry in data.get("models", []):
            name = entry.get("name") or ""
            if name == model or (":" not in model and name == f"{model}:latest"):
                return entry.get("digest")
    except Exception:
        return None
    return None


@dataclass
class LLMClient:
    backend: str = "ollama"
    model: str = "qwen3.5:4b"
    host: str = field(default_factory=lambda: os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"))
    api_key: str = field(default_factory=lambda: os.environ.get("OPENAI_API_KEY", ""))
    timeout_s: int = 180
    max_consecutive_transport_failures: int = 5
    model_digest: str | None = None
    _consecutive_transport_failures: int = field(default=0, init=False, repr=False)

    def __post_init__(self) -> None:
        self.host = normalize_host_url(self.host)
        if self.backend == "ollama" and self.model_digest is None:
            self.model_digest = resolve_ollama_model_digest(self.host, self.model)

    def _record_transport_outcome(self, failed: bool, error: str | None) -> None:
        if failed:
            self._consecutive_transport_failures += 1
            if (
                self.max_consecutive_transport_failures > 0
                and self._consecutive_transport_failures >= self.max_consecutive_transport_failures
            ):
                raise TransportCircuitBreakerError(
                    f"Aborting after {self._consecutive_transport_failures} consecutive "
                    f"transport failures on {self.backend} ({self.host}, model={self.model}). "
                    f"Last error: {error}"
                )
        else:
            self._consecutive_transport_failures = 0

    def chat(
        self,
        *,
        system_prompt: str | None,
        user_prompt: str,
        temperature: float = 0.0,
        seed: int = 42,
        num_predict: int = 512,
        num_ctx: int | None = None,
        think: bool = False,
        response_format: str | dict[str, Any] | None = None,
    ) -> LLMResponse:
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})

        t0 = time.perf_counter()
        ts = utc_now_iso()
        try:
            if self.backend == "ollama":
                options: dict[str, Any] = {
                    "temperature": float(temperature),
                    "seed": int(seed),
                    "num_predict": int(num_predict),
                }
                if num_ctx is not None:
                    options["num_ctx"] = int(num_ctx)
                payload: dict[str, Any] = {
                    "model": self.model,
                    "messages": messages,
                    "stream": False,
                    "think": bool(think),
                    "options": options,
                }
                if response_format is not None:
                    payload["format"] = response_format
                url = f"{self.host.rstrip('/')}/api/chat"
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                content = str((raw.get("message") or {}).get("content", ""))
                resp_obj = LLMResponse(
                    content=content,
                    raw_response=raw,
                    status="OK",
                    done_reason=raw.get("done_reason"),
                    prompt_tokens=int(raw.get("prompt_eval_count") or 0),
                    output_tokens=int(raw.get("eval_count") or 0),
                    elapsed_s=time.perf_counter() - t0,
                    total_duration_ns=raw.get("total_duration"),
                    eval_duration_ns=raw.get("eval_duration"),
                    error=None,
                    model=self.model,
                    model_digest=self.model_digest,
                    timestamp_utc=ts,
                )
                self._record_transport_outcome(False, None)
                return resp_obj

            if self.backend == "openai":
                payload = {
                    "model": self.model,
                    "messages": messages,
                    "temperature": float(temperature),
                    "seed": int(seed),
                    "max_tokens": int(num_predict),
                }
                if response_format == "json":
                    payload["response_format"] = {"type": "json_object"}
                elif isinstance(response_format, dict):
                    payload["response_format"] = response_format
                headers = {"Content-Type": "application/json"}
                if self.api_key:
                    headers["Authorization"] = f"Bearer {self.api_key}"
                url = f"{self.host.rstrip('/')}/v1/chat/completions"
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers=headers,
                )
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
                choice = (raw.get("choices") or [{}])[0]
                content = str((choice.get("message") or {}).get("content", ""))
                usage = raw.get("usage") or {}
                resp_obj = LLMResponse(
                    content=content,
                    raw_response=raw,
                    status="OK",
                    done_reason=choice.get("finish_reason"),
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    output_tokens=int(usage.get("completion_tokens") or 0),
                    elapsed_s=time.perf_counter() - t0,
                    total_duration_ns=None,
                    eval_duration_ns=None,
                    error=None,
                    model=self.model,
                    model_digest=self.model_digest,
                    timestamp_utc=ts,
                )
                self._record_transport_outcome(False, None)
                return resp_obj

            raise ValueError(f"Unsupported backend: {self.backend!r} (expected 'ollama' or 'openai')")
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            resp_obj = LLMResponse(
                content="",
                raw_response=None,
                status="TRANSPORT_ERROR",
                done_reason=None,
                prompt_tokens=0,
                output_tokens=0,
                elapsed_s=time.perf_counter() - t0,
                total_duration_ns=None,
                eval_duration_ns=None,
                error=err_msg,
                model=self.model,
                model_digest=self.model_digest,
                timestamp_utc=ts,
            )
            self._record_transport_outcome(True, err_msg)
            return resp_obj


@dataclass(frozen=True)
class RunLockConfig:
    """Immutable run identity bound to every checkpoint JSONL file."""

    experiment: str
    backend: str
    model: str
    model_digest: str | None
    prompt_hashes: dict[str, str]
    dataset_id: str
    dataset_sha256: str
    retrieval_config: dict[str, Any]
    generation_params: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["lock_sha256"] = self.lock_sha256()
        return payload

    def lock_sha256(self) -> str:
        return sha256_text(canonical_json(asdict(self)))


class LockedCheckpointStore:
    """JSONL checkpoint store with mandatory locked-configuration verification.

    Refuses to resume an existing checkpoint file unless its paired
    `<checkpoint>.run_lock.json` exists and matches the current `RunLockConfig`.
    """

    def __init__(self, checkpoint_path: Path, lock_config: RunLockConfig, key_field: str = "item_id") -> None:
        self.checkpoint_path = Path(checkpoint_path)
        self.lock_path = self.checkpoint_path.with_suffix(".run_lock.json")
        self.lock_config = lock_config
        self.key_field = key_field
        self._verify_or_write_lock()

    def _verify_or_write_lock(self) -> None:
        expected = self.lock_config.to_dict()
        if self.checkpoint_path.exists() and self.checkpoint_path.stat().st_size > 0:
            if not self.lock_path.exists():
                raise CheckpointIncompatibleError(
                    f"Existing checkpoint {self.checkpoint_path} has no paired lock manifest "
                    f"({self.lock_path}). Refusing unverified checkpoint reuse; specify a "
                    f"fresh output directory or remove the legacy checkpoint."
                )
            existing = json.loads(self.lock_path.read_text(encoding="utf-8"))
            if existing.get("lock_sha256") != expected["lock_sha256"]:
                diffs = []
                for field_name in (
                    "experiment",
                    "backend",
                    "model",
                    "model_digest",
                    "prompt_hashes",
                    "dataset_id",
                    "dataset_sha256",
                    "retrieval_config",
                    "generation_params",
                ):
                    if existing.get(field_name) != expected.get(field_name):
                        diffs.append(
                            f"  - {field_name}: checkpoint={existing.get(field_name)!r} "
                            f"!= current={expected.get(field_name)!r}"
                        )
                raise CheckpointIncompatibleError(
                    f"Incompatible checkpoint lock for {self.checkpoint_path}:\n"
                    + "\n".join(diffs)
                    + "\nUse a fresh --out-dir instead of reusing an incompatible checkpoint."
                )
        else:
            self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            if self.lock_path.exists():
                existing = json.loads(self.lock_path.read_text(encoding="utf-8"))
                if existing.get("lock_sha256") != expected["lock_sha256"]:
                    raise CheckpointIncompatibleError(
                        f"Existing run lock {self.lock_path} does not match current configuration "
                        f"({existing.get('lock_sha256')} != {expected['lock_sha256']}). "
                        f"Use a fresh --out-dir."
                    )
            else:
                self.lock_path.write_text(
                    json.dumps(expected, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )

    def load_completed(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        if not self.checkpoint_path.exists():
            return out
        with self.checkpoint_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                out[str(rec[self.key_field])] = rec
        return out

    def append(self, record: dict[str, Any]) -> None:
        self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        with self.checkpoint_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_jsonl_checkpoint(path: Path, key_field: str = "item_id") -> dict[str, dict[str, Any]]:
    """Read-only JSONL loader (for archived/scoring tools only; runners use LockedCheckpointStore)."""
    out: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return out
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            out[str(rec[key_field])] = rec
    return out


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
