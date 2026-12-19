"""Verification tests for the frozen corrected F2 artifact and Mode A archived OATutor reproduction."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "experiments" / "f2_filtering"))
sys.path.insert(0, str(REPO_ROOT / "experiments" / "external_validation"))

from run_oatutor_panel import evaluate_archived_panel  # noqa: E402
from train_and_eval_f2 import EXPECTED_ARTIFACT_SHA256, verify_artifact  # noqa: E402


def _artifact_path() -> Path:
    for rel in (
        Path("artifacts/f2/AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json"),
        Path("models/f2/AARECO_F2_SCORE_BY_COMPETENCY_ID_V1.json"),
    ):
        p = REPO_ROOT / rel
        if p.exists():
            return p
    pytest.fail("Frozen F2 artifact not found")


def test_frozen_f2_artifact_sha256_and_parity() -> None:
    path = _artifact_path()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == EXPECTED_ARTIFACT_SHA256
    res = verify_artifact(path)
    assert res["sha256_verified"] is True
    assert res["n_features"] == 22
    assert res["threshold"] == pytest.approx(0.40, abs=1e-12)
    assert res["parity_keep_high"] is True
    assert res["parity_keep_low"] is False


@pytest.mark.parametrize(
    ("panel", "expected_b4", "expected_b5", "expected_b6"),
    [
        ("college_algebra", 0.6178, 0.5745, 0.5850),
        ("elementary_algebra", 0.5378, 0.5495, 0.5947),
        ("intro_statistics", 0.3722, 0.2706, 0.3168),
    ],
)
def test_oatutor_archived_mode_a_reproduction(
    panel: str, expected_b4: float, expected_b5: float, expected_b6: float
) -> None:
    panel_dir = next(
        (
            REPO_ROOT / rel
            for rel in (Path(f"data/splits/oatutor_{panel}"), Path(f"data/external/oatutor_{panel}"))
            if (REPO_ROOT / rel / "items.jsonl").exists()
        ),
        None,
    )
    assert panel_dir is not None, f"Missing OATutor panel directory for {panel}"
    res = evaluate_archived_panel(panel, panel_dir)
    assert res["arms"]["B4_LBG_BM25_LLM"]["f1"] == pytest.approx(expected_b4, abs=1e-4)
    assert res["arms"]["B5_BGEM3_LLM"]["f1"] == pytest.approx(expected_b5, abs=1e-4)
    assert res["arms"]["B6_BGEM3_LLM_F2"]["f1"] == pytest.approx(expected_b6, abs=1e-4)
