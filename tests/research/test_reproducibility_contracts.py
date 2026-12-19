"""Unit tests for reproducibility contracts: checkpoint isolation, circuit breaker,
exact 08e12eb policy/graph processing, top-1 OATutor baselines, and diagnostics coverage.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "src"))

from experiments.common_llm import (
    CheckpointIncompatibleError,
    LLMClient,
    LockedCheckpointStore,
    RunLockConfig,
    TransportCircuitBreakerError,
    normalize_host_url,
)
from experiments.common_policy import (
    d2_prefer_child,
    decode_llm_response,
    evaluate_common_policy,
    parse_evidence_rows,
    parse_selected_ids,
)
from experiments.external_validation.run_oatutor_panel import TOP1_BASELINES, compute_top1_baselines
from moodle_competency.f2_rank_features import RANKERS, CompetencyRanking


def _sample_lock(model: str = "qwen3.5:4b", seed: int = 42) -> RunLockConfig:
    return RunLockConfig(
        experiment="unit_test_exp",
        backend="ollama",
        model=model,
        model_digest="d8b0f5e9760cd168",
        prompt_hashes={"system": "abc123"},
        dataset_id="test_ds",
        dataset_sha256="deadbeef",
        retrieval_config={"top_k": 5},
        generation_params={"temperature": 0.0, "seed": seed, "num_predict": 512},
    )


def test_normalize_host_url_handles_ollama_bind_env() -> None:
    assert normalize_host_url("0.0.0.0:11434") == "http://127.0.0.1:11434"
    assert normalize_host_url("http://0.0.0.0:11434/") == "http://127.0.0.1:11434"
    assert normalize_host_url("127.0.0.1:11434") == "http://127.0.0.1:11434"
    assert normalize_host_url("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"


def test_checkpoint_isolation_rejects_mismatched_config(tmp_path: Path) -> None:
    ckpt = tmp_path / "run.jsonl"
    store = LockedCheckpointStore(ckpt, _sample_lock(model="qwen3.5:4b", seed=42), key_field="item_id")
    store.append({"item_id": "item_1", "accepted_ids": ["C1"]})
    assert "item_1" in store.load_completed()

    # Exact same lock resumes cleanly
    same_store = LockedCheckpointStore(ckpt, _sample_lock(model="qwen3.5:4b", seed=42), key_field="item_id")
    assert same_store.load_completed()["item_1"]["accepted_ids"] == ["C1"]

    # Different model or generation seed must be rejected
    with pytest.raises(CheckpointIncompatibleError):
        LockedCheckpointStore(ckpt, _sample_lock(model="gemma3:4b", seed=42), key_field="item_id")
    with pytest.raises(CheckpointIncompatibleError):
        LockedCheckpointStore(ckpt, _sample_lock(model="qwen3.5:4b", seed=99), key_field="item_id")


def test_checkpoint_isolation_rejects_untracked_legacy_jsonl(tmp_path: Path) -> None:
    ckpt = tmp_path / "legacy.jsonl"
    ckpt.write_text(json.dumps({"item_id": "item_1"}) + "\n", encoding="utf-8")
    with pytest.raises(CheckpointIncompatibleError):
        LockedCheckpointStore(ckpt, _sample_lock(), key_field="item_id")


def test_transport_circuit_breaker_aborts_after_threshold() -> None:
    client = LLMClient(
        backend="ollama",
        model="qwen3.5:4b",
        host="http://127.0.0.1:1",  # guaranteed connection refused
        timeout_s=1,
        max_consecutive_transport_failures=2,
        model_digest="test",
    )
    r1 = client.chat(system_prompt=None, user_prompt="ping", num_predict=4)
    assert r1.status == "TRANSPORT_ERROR"
    assert r1.error is not None
    with pytest.raises(TransportCircuitBreakerError):
        client.chat(system_prompt=None, user_prompt="ping", num_predict=4)


def test_08e12eb_strict_decoding_and_d2_prefer_child() -> None:
    # Truncated response rejected
    _, st = decode_llm_response(content='{"selected_ids":["C1"]}', transport_status="OK", done_reason="length")
    assert st == "TRUNCATED"

    # Duplicate JSON key rejected
    _, st_dup = decode_llm_response(
        content='{"selected_ids":["C1"],"selected_ids":["C2"]}', transport_status="OK", done_reason="stop"
    )
    assert st_dup == "PARSE_FAIL"

    # Valid decoding + unauthorized split + d2_prefer_child parent drop
    raw = json.dumps(
        {
            "selected_ids": ["P", "CH", "UNAUTH"],
            "evidence": [
                {"id": "P", "quotes": ["linear equations"]},
                {"id": "CH", "quotes": ["isolate unknown"]},
            ],
        }
    )
    obj, st_ok = decode_llm_response(content=raw, transport_status="OK", done_reason="stop")
    assert st_ok == "VALID" and obj is not None
    sel, unauth, st_sel = parse_selected_ids(obj, {"P", "CH"})
    assert st_sel == "VALID" and sel == ["P", "CH"] and unauth == ["UNAUTH"]
    ev, st_ev = parse_evidence_rows(obj)
    assert st_ev == "VALID" and ev is not None

    ontology = {
        "P": {"neighbors": {"children": ["CH"]}},
        "CH": {"neighbors": {"children": []}},
    }
    item = {
        "item_id": "x1",
        "text": "Solve linear equations by deciding how to isolate unknown variables.",
        "ordered_candidate_ids": ["P", "CH"],
    }
    _, _, pre_graph, final_ids = evaluate_common_policy(item, sel, ev, ontology)
    assert pre_graph == ["CH", "P"]
    assert final_ids == ["CH"]
    assert d2_prefer_child({"P", "CH"}, ontology) == {"CH"}


def test_oatutor_top1_baselines_match_rankers() -> None:
    catalogue = ("S1", "S2", "S3")
    rankings = {
        "it1": {
            rk: CompetencyRanking(
                ("S2", "S1", "S3") if rk == "bge" else ("S1", "S2", "S3"),
                {"S1": 0.5, "S2": 0.9 if rk == "bge" else 0.4, "S3": 0.1},
                catalogue,
            )
            for rk in RANKERS
        }
    }
    top1 = compute_top1_baselines(rankings, ["it1"])
    assert set(top1.keys()) == {arm for arm, _ in TOP1_BASELINES}
    assert top1["B2_BGE_TOP1"]["it1"] == ["S2"]
    assert top1["B0_BM25_TOP1"]["it1"] == ["S1"]


def test_additional_diagnostics_and_revision_artifacts_present() -> None:
    diag_csv = REPO_ROOT / "results" / "summary" / "additional_diagnostics_and_lifecycle.csv"
    assert diag_csv.exists()
    with diag_csv.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    datasets = {r["dataset_or_experiment"] for r in rows}
    assert any("ScienceQA" in d for d in datasets)
    assert any("Fishtank" in d for d in datasets)
    assert any("MathFish" in d for d in datasets)
    assert any("OATutor" in d for d in datasets)
    assert any("UTC Maintenance" in d for d in datasets)

    rev_csv = REPO_ROOT / "data" / "splits" / "oatutor_revision_control" / "METRICS_REVISION_EVENTS.csv"
    assert rev_csv.exists()
    sqa_csv = REPO_ROOT / "data" / "splits" / "scienceqa_diagnostic" / "METRICS_BY_TASK.csv"
    assert sqa_csv.exists()
