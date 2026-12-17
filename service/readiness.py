"""Warm serving for the local Ollama backend (closure run 20261213T102215Z).

``/health`` says the process is up. ``/ready`` says a request would be served warm: the configured model is resident in
Ollama (``/api/ps``) and the corrected-F2 encoders, when enabled, were loaded at startup. With
``ALIGNMENT_OLLAMA_PRELOAD`` set, the model is loaded once in a background thread at startup (``/api/generate`` with an
empty prompt, which loads without generating), so the first teacher request does not pay the cold load inside the
Moodle request timeout. Nothing here changes a prompt, an option or an answer.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from typing import Any, Callable

Fetch = Callable[[str, dict[str, Any] | None, float], dict[str, Any]]


def _fetch(url: str, payload: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"},
                                     method="GET" if payload is None else "POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - local Ollama host only
        return json.loads(response.read().decode("utf-8") or "{}")


def _same_model(name: str, model: str) -> bool:
    return name == model or name.split(":", 1)[0] == model or (":" not in model and name == f"{model}:latest")


class Warmup:
    """Preload state and residency probe for one Ollama model."""

    def __init__(self, host: str, model: str, *, keep_alive: str | None, fetch: Fetch | None = None,
                 load_timeout: float = 300.0, probe_timeout: float = 3.0) -> None:
        self.host = host.rstrip("/")
        self.model = model
        self.keep_alive = keep_alive or "30m"
        self._fetch = fetch or _fetch
        self.load_timeout = load_timeout
        self.probe_timeout = probe_timeout
        self.state: dict[str, Any] = {"preload": "not_requested"}
        self._lock = threading.Lock()

    def preload(self) -> dict[str, Any]:
        with self._lock:
            self.state = {"preload": "loading", "started": time.time()}
        t0 = time.monotonic()
        try:
            answer = self._fetch(f"{self.host}/api/generate",
                                 {"model": self.model, "prompt": "", "stream": False, "keep_alive": self.keep_alive},
                                 self.load_timeout)
            state = {"preload": "done", "seconds": round(time.monotonic() - t0, 2),
                     "load_duration_ms": round(int(answer.get("load_duration") or 0) / 1e6, 1)}
        except Exception as error:  # noqa: BLE001 - recorded, surfaced by /ready, never raised into startup
            state = {"preload": "failed", "seconds": round(time.monotonic() - t0, 2), "error": type(error).__name__}
        with self._lock:
            self.state = state
        return state

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.preload, name="ollama-preload", daemon=True)
        thread.start()
        return thread

    def resident(self) -> bool:
        try:
            models = self._fetch(f"{self.host}/api/ps", None, self.probe_timeout).get("models") or []
        except Exception:  # noqa: BLE001 - an unreachable Ollama is simply not ready
            return False
        return any(_same_model(str(m.get("name") or m.get("model") or ""), self.model) for m in models)

    def deep(self, *, f2: str, ledger_ok: bool) -> tuple[bool, dict[str, Any]]:
        """Readiness that proves serving works: one tiny real inference (1 token, temperature 0) on the configured model,
        plus F2 encoders warm and the maintenance ledger writable. Costs one model call, so the route is authenticated."""
        t0 = time.monotonic()
        try:
            answer = self._fetch(f"{self.host}/api/generate",
                                 {"model": self.model, "prompt": "Reply with OK.", "stream": False, "keep_alive": self.keep_alive,
                                  "options": {"num_predict": 1, "temperature": 0}}, self.load_timeout)
            inference = {"ok": bool(answer.get("done", True)), "seconds": round(time.monotonic() - t0, 3),
                         "load_duration_ms": round(int(answer.get("load_duration") or 0) / 1e6, 1)}
        except Exception as error:  # noqa: BLE001
            inference = {"ok": False, "seconds": round(time.monotonic() - t0, 3), "error": type(error).__name__}
        ready = inference["ok"] and f2 in ("off", "warm") and ledger_ok
        return ready, {"status": "ready" if ready else "not_ready", "model": self.model, "inference": inference,
                       "f2_encoders": f2, "ledger_writable": ledger_ok}

    def report(self, *, f2: str) -> tuple[bool, dict[str, Any]]:
        resident = self.resident()
        with self._lock:
            preload = dict(self.state)
        preload.pop("started", None)
        ready = resident and f2 in ("off", "warm")
        return ready, {"status": "ready" if ready else "not_ready", "model": self.model, "model_resident": resident,
                       "f2_encoders": f2, "preload": preload}
