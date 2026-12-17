"""Layered time budget of the alignment service (closure run 20261213T102215Z): no hidden retries by default, a per-call
timeout, and a whole-analysis deadline that fails closed instead of answering after the Moodle plugin gave up."""
import time

import pytest

from moodle_competency import runtime_analysis as ra
from service.config import ConfigurationError, load_settings

TOKEN = "t" * 40


def settings(**extra):
    return load_settings({"ALIGNMENT_SERVICE_TOKEN": TOKEN, "ALIGNMENT_BACKEND": "ollama", **extra})


def test_defaults_have_one_attempt_and_a_deadline_below_the_plugin_timeout():
    s = settings()
    assert s.ollama_max_attempts == 1
    assert s.ollama_timeout_seconds == 90
    assert s.analysis_deadline_seconds == 240
    assert s.analysis_deadline_seconds < 300  # plugin request timeout used by the closure pilot


@pytest.mark.parametrize("name,value", [("ALIGNMENT_OLLAMA_MAX_ATTEMPTS", "0"), ("ALIGNMENT_OLLAMA_MAX_ATTEMPTS", "7"),
                                        ("ALIGNMENT_OLLAMA_TIMEOUT_SECONDS", "5"), ("ALIGNMENT_ANALYSIS_DEADLINE_SECONDS", "10")])
def test_out_of_range_values_are_rejected(name, value):
    with pytest.raises(ConfigurationError):
        settings(**{name: value})


class _Recorder:
    calls: list = []

    def __init__(self, **kwargs):
        _Recorder.calls.append(kwargs)

    def align(self, task):
        return {"ok": True}, {"raw": 1}, {"prompt_tokens": 1}

    def close(self):
        pass


def test_backend_passes_one_attempt_and_capped_timeout(monkeypatch):
    import moodle_competency.ollama_alignment as oa
    monkeypatch.setattr(oa, "OllamaAlignmentClient", _Recorder)
    _Recorder.calls = []
    b = ra.OllamaRuntimeBackend(model="qwen3.5:4b", probe=lambda: ["qwen3.5:4b"], timeout_seconds=90, maximum_attempts=1, deadline_seconds=240)
    b.align({"fragment_id": "f"})
    assert _Recorder.calls[0]["maximum_attempts"] == 1
    assert 0 < _Recorder.calls[0]["timeout"] <= 90


def test_exhausted_deadline_fails_closed_without_a_call(monkeypatch):
    import moodle_competency.ollama_alignment as oa
    monkeypatch.setattr(oa, "OllamaAlignmentClient", _Recorder)
    _Recorder.calls = []
    b = ra.OllamaRuntimeBackend(model="qwen3.5:4b", probe=lambda: ["qwen3.5:4b"], timeout_seconds=90, maximum_attempts=1, deadline_seconds=30)
    b._deadline = time.monotonic() + 1  # simulate an analysis that already used its budget
    with pytest.raises(ra.BackendUnavailableError):
        b.align({"fragment_id": "f"})
    assert _Recorder.calls == []


def test_remaining_deadline_caps_the_call_timeout(monkeypatch):
    import moodle_competency.ollama_alignment as oa
    monkeypatch.setattr(oa, "OllamaAlignmentClient", _Recorder)
    _Recorder.calls = []
    b = ra.OllamaRuntimeBackend(model="qwen3.5:4b", probe=lambda: ["qwen3.5:4b"], timeout_seconds=90, maximum_attempts=1, deadline_seconds=60)
    b._deadline = time.monotonic() + 20
    b.align({"fragment_id": "f"})
    assert _Recorder.calls[0]["timeout"] <= 20


def test_historical_callers_keep_the_client_defaults(monkeypatch):
    import moodle_competency.ollama_alignment as oa
    monkeypatch.setattr(oa, "OllamaAlignmentClient", _Recorder)
    _Recorder.calls = []
    ra.OllamaRuntimeBackend(model="qwen3.5:4b", probe=lambda: ["qwen3.5:4b"]).align({"fragment_id": "f"})
    assert _Recorder.calls[0] == {"model": "qwen3.5:4b"}
