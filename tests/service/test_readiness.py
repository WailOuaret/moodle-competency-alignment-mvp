"""Warm serving (closure run 20261213T102215Z): opt-in model preload, the /ready residency probe, and keep_alive that is
sent only when configured so historical research request bodies stay byte-identical."""
from __future__ import annotations

import threading

import pytest

from service import readiness
from service.config import ConfigurationError, load_settings
from service.readiness import Warmup

TOKEN = "t" * 40


class FakeOllama:
    def __init__(self, resident=(), fail_load=False):
        self.resident = list(resident)
        self.fail_load = fail_load
        self.calls = []

    def __call__(self, url, payload, timeout):
        self.calls.append((url, payload, timeout))
        if url.endswith("/api/generate"):
            if self.fail_load:
                raise OSError("load failed")
            self.resident.append(payload["model"])
            return {"done": True, "load_duration": 4_200_000_000}
        if url.endswith("/api/ps"):
            return {"models": [{"name": m} for m in self.resident]}
        raise AssertionError(url)


def test_preload_loads_without_generating_and_reports_ready():
    fake = FakeOllama()
    w = Warmup("http://127.0.0.1:11434", "qwen3.5:4b", keep_alive="30m", fetch=fake)
    assert w.report(f2="warm")[0] is False
    state = w.preload()
    assert state["preload"] == "done" and state["load_duration_ms"] == 4200.0
    url, payload, _ = fake.calls[1]
    assert url.endswith("/api/generate") and payload == {"model": "qwen3.5:4b", "prompt": "", "stream": False, "keep_alive": "30m"}
    ready, body = w.report(f2="warm")
    assert ready and body["status"] == "ready" and body["model_resident"] is True


def test_failed_preload_is_reported_not_raised():
    w = Warmup("http://h:1", "qwen3.5:4b", keep_alive=None, fetch=FakeOllama(fail_load=True))
    assert w.preload() == {"preload": "failed", "seconds": pytest.approx(0, abs=1), "error": "OSError"}
    ready, body = w.report(f2="off")
    assert not ready and body["status"] == "not_ready"


def test_unreachable_ollama_is_not_ready():
    def down(url, payload, timeout):
        raise OSError("refused")
    assert Warmup("http://h:1", "m", keep_alive=None, fetch=down).report(f2="off")[0] is False


def test_ready_needs_the_configured_model_not_another_one():
    w = Warmup("http://h:1", "qwen3.5:4b", keep_alive=None, fetch=FakeOllama(resident=["gemma3:4b"]))
    assert w.report(f2="off")[0] is False


def test_background_start_does_not_block():
    gate = threading.Event()
    def slow(url, payload, timeout):
        gate.wait(5)
        return {}
    w = Warmup("http://h:1", "m", keep_alive=None, fetch=slow)
    t = w.start()
    assert w.state["preload"] == "loading"
    gate.set(); t.join(5)
    assert w.state["preload"] == "done"


def test_keep_alive_setting_is_validated():
    base = {"ALIGNMENT_SERVICE_TOKEN": TOKEN, "ALIGNMENT_BACKEND": "ollama"}
    assert load_settings(base).ollama_keep_alive is None and load_settings(base).ollama_preload is False
    s = load_settings({**base, "ALIGNMENT_OLLAMA_KEEP_ALIVE": "30m", "ALIGNMENT_OLLAMA_PRELOAD": "1"})
    assert s.ollama_keep_alive == "30m" and s.ollama_preload is True
    for bad in ("-1", "forever", "30", "0m"):
        with pytest.raises(ConfigurationError):
            load_settings({**base, "ALIGNMENT_OLLAMA_KEEP_ALIVE": bad})


def test_keep_alive_is_sent_only_when_configured():
    from moodle_competency.ollama_alignment import OllamaAlignmentClient

    class Captured(Exception):
        pass

    def body_of(client):
        def send(*args, **kwargs):
            raise Captured(kwargs.get("payload"))
        client._request = send
        try:
            client.align({"fragment_id": "page:1#f001", "allowed_idnumbers": ["GI_C1_1"], "prompt": "Align this fragment.", "fragment_text": "Students design software."})
        except Captured as c:
            return c.args[0]
        except Exception:  # noqa: BLE001
            return client.last_request_body
        return client.last_request_body

    plain = body_of(OllamaAlignmentClient(host="http://127.0.0.1:11434", model="qwen3.5:4b", allow_windows_curl_fallback=False))
    warm = body_of(OllamaAlignmentClient(host="http://127.0.0.1:11434", model="qwen3.5:4b", allow_windows_curl_fallback=False, keep_alive="30m"))
    assert plain is not None and warm is not None
    assert "keep_alive" not in plain
    assert warm["keep_alive"] == "30m"
    assert {k: v for k, v in warm.items() if k != "keep_alive"} == plain


def test_ready_route_with_mock_backend(client):
    r = client.get("/ready")
    assert r.status_code == 200 and r.json()["status"] == "ready"


def test_ready_route_with_ollama_backend_reflects_residency(monkeypatch):
    fake = FakeOllama()
    monkeypatch.setattr(readiness, "_fetch", fake)
    from fastapi.testclient import TestClient
    from service.main import create_app
    settings = load_settings({"ALIGNMENT_SERVICE_TOKEN": TOKEN, "ALIGNMENT_BACKEND": "ollama", "ALIGNMENT_MODEL": "qwen3.5:4b"})
    with TestClient(create_app(settings)) as c:
        assert c.get("/ready").status_code == 503
        fake.resident.append("qwen3.5:4b")
        r = c.get("/ready")
        assert r.status_code == 200 and r.json()["model_resident"] is True and r.json()["f2_encoders"] == "off"
        assert TOKEN not in r.text


def test_deep_readiness_makes_one_tiny_inference():
    fake = FakeOllama(resident=["qwen3.5:4b"])
    w = Warmup("http://h:1", "qwen3.5:4b", keep_alive="30m", fetch=fake)
    ready, body = w.deep(f2="warm", ledger_ok=True)
    assert ready and body["inference"]["ok"]
    url, payload, _ = fake.calls[-1]
    assert url.endswith("/api/generate") and payload["options"] == {"num_predict": 1, "temperature": 0}
    assert w.deep(f2="warm", ledger_ok=False)[0] is False


def test_deep_readiness_requires_the_token(monkeypatch):
    fake = FakeOllama(resident=["qwen3.5:4b"])
    monkeypatch.setattr(readiness, "_fetch", fake)
    from fastapi.testclient import TestClient
    from service.main import create_app
    settings = load_settings({"ALIGNMENT_SERVICE_TOKEN": TOKEN, "ALIGNMENT_BACKEND": "ollama", "ALIGNMENT_MODEL": "qwen3.5:4b"})
    with TestClient(create_app(settings)) as c:
        assert c.get("/v1/readiness").status_code == 401
        assert fake.calls == []
        r = c.get("/v1/readiness", headers={"Authorization": f"Bearer {TOKEN}"})
        assert r.status_code == 200 and r.json()["inference"]["ok"] is True
