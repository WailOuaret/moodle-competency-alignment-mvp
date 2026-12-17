from moodle_competency.research_evidence_policies import (
    apply_policy,
    find_literal_source_spans,
    normalize_ws,
    quote_status,
)


def test_quote_status_exact_and_ws_repair():
    text = "Alpha   beta gamma"
    assert quote_status("Alpha   beta", text) == "exact"
    assert quote_status("Alpha beta", text) == "safe_ws_repair"
    assert quote_status("missing", text) == "absent"


def test_v0_rejects_whole_response():
    selected = [{"idnumber": "GI_C1", "evidence": ["Alpha"]}]
    out = apply_policy(
        selected=selected,
        fragment_text="Alpha beta",
        policy="V0_FROZEN",
        response_valid=False,
    )
    assert out["accepted_ids"] == []
    assert out["rejected_response"] is True


def test_v1_keeps_only_exact_assoc():
    selected = [
        {"idnumber": "GI_C1", "evidence": ["Alpha"]},
        {"idnumber": "GI_C2", "evidence": ["not present"]},
    ]
    out = apply_policy(
        selected=selected,
        fragment_text="Alpha beta",
        policy="V1_PER_ASSOC",
        response_valid=False,
    )
    assert out["accepted_ids"] == ["GI_C1"]


def test_v4_pending_teacher_queue():
    selected = [{"idnumber": "GI_C2", "evidence": ["paraphrase only"]}]
    out = apply_policy(
        selected=selected,
        fragment_text="Alpha beta",
        policy="V4_SPLIT_STATUS",
        response_valid=False,
    )
    assert out["accepted_ids"] == []
    assert out["pending_teacher_ids"] == ["GI_C2"]


def test_anchored_exact_slice_offsets():
    src = "Hello world competency"
    span = find_literal_source_spans(src, "world", allowed_candidates=["GI_C1"], selected_id="GI_C1")
    assert span.status == "EXACT_VERIFIED"
    assert span.start == 6
    assert span.end == 11
    assert src[span.start : span.end] == "world"
    assert span.literal_slice == "world"


def test_anchored_multiline_tabs_crlf_nbsp():
    src = "line1\r\n\tline2\u00a0line3"
    quote = "line1\r\n\tline2\u00a0line3"
    span = find_literal_source_spans(src, quote)
    assert span.status == "EXACT_VERIFIED"
    assert span.literal_slice == quote

    # whitespace-tolerant: collapse CRLF/tab/nbsp to spaces in the quote
    span2 = find_literal_source_spans(src, "line1 line2 line3")
    assert span2.status == "WHITESPACE_RECONSTRUCTED_EXACT"
    assert src[span2.start : span2.end] == span2.literal_slice
    assert normalize_ws(span2.literal_slice) == "line1 line2 line3"


def test_anchored_ambiguous_repeated_quote():
    src = "foo bar foo bar"
    span = find_literal_source_spans(src, "foo")
    assert span.status == "AMBIGUOUS_PENDING_REVIEW"
    assert span.match_count == 2


def test_anchored_rejects_paraphrase_and_punct_change():
    src = "machine learning systems"
    assert find_literal_source_spans(src, "ML systems").status == "MISSING_PENDING_REVIEW"
    assert find_literal_source_spans(src, "machine-learning systems").status == (
        "MISSING_PENDING_REVIEW"
    )


def test_anchored_rejects_unsupported_id():
    span = find_literal_source_spans(
        "alpha",
        "alpha",
        allowed_candidates=["GI_C1"],
        selected_id="GI_C9",
    )
    assert span.status == "INVALID_COMPETENCY_ID"


def test_anchored_policy_allowlist_and_accept():
    selected = [
        {"idnumber": "GI_C1", "evidence": ["Alpha"]},
        {"idnumber": "GI_C9", "evidence": ["Alpha"]},
        {"idnumber": "GI_C2", "evidence": ["not in source"]},
    ]
    out = apply_policy(
        selected=selected,
        fragment_text="Alpha beta",
        policy="V2_ANCHORED",
        allowed_candidates=["GI_C1", "GI_C2"],
    )
    assert out["accepted_ids"] == ["GI_C1"]
    statuses = {d["competency_id"]: d["status"] for d in out["decisions"]}
    assert statuses["GI_C9"] == "INVALID_COMPETENCY_ID"
    assert statuses["GI_C2"] == "MISSING_PENDING_REVIEW"


def test_anchored_duplicate_id_rejected():
    selected = [
        {"idnumber": "GI_C1", "evidence": ["Alpha"]},
        {"idnumber": "GI_C1", "evidence": ["Alpha"]},
    ]
    out = apply_policy(
        selected=selected,
        fragment_text="Alpha",
        policy="V2_ANCHORED",
        allowed_candidates=["GI_C1"],
    )
    assert out["accepted_ids"] == ["GI_C1"]
    assert any(d["status"] == "BAD_SCHEMA" for d in out["decisions"])


def test_anchored_empty_source_and_truncated():
    assert find_literal_source_spans("", "x").status == "MISSING_PENDING_REVIEW"
    src = "abcdef"
    assert find_literal_source_spans(src, "abcdefg").status == "MISSING_PENDING_REVIEW"


def test_anchored_whitespace_only_and_zwsp():
    src = "a b"
    assert find_literal_source_spans(src, "   ").status == "MISSING_PENDING_REVIEW"
    # zero-width space in quote but not in source → missing
    assert find_literal_source_spans(src, "a\u200bb").status == "MISSING_PENDING_REVIEW"


def test_anchored_combining_marks_exact_only_if_present():
    src = "cafe\u0301"  # e + combining acute
    span = find_literal_source_spans(src, "cafe\u0301")
    assert span.status == "EXACT_VERIFIED"
    # precomposed é is not the same contiguous bytes/codepoints
    assert find_literal_source_spans(src, "caf\u00e9").status == "MISSING_PENDING_REVIEW"


def test_accepted_literal_always_substring():
    src = "The  quick\tbrown fox"
    for quote in ["The  quick\tbrown", "The quick brown"]:
        out = apply_policy(
            selected=[{"idnumber": "GI_C1", "evidence": [quote]}],
            fragment_text=src,
            policy="V2_ANCHORED",
            allowed_candidates=["GI_C1"],
        )
        if out["accepted_ids"]:
            dec = out["decisions"][0]
            lit = dec["span"]["literal_slice"]
            assert lit in src
            assert src[dec["span"]["start"] : dec["span"]["end"]] == lit


def test_v2_anchored_whole_response_rejects_despite_valid_quote():
    """Problem A: response_valid=False must not accept any competency."""
    selected = [{"idnumber": "GI_C1", "evidence": ["Alpha"]}]
    out = apply_policy(
        selected=selected,
        fragment_text="Alpha beta",
        policy="V2_ANCHORED",
        response_valid=False,
        allowed_candidates=["GI_C1"],
    )
    assert out["accepted_ids"] == []
    assert out["rejected_response"] is True
    assert out["pending_teacher_ids"] == []


def test_v2_anchored_empty_allowlist_is_deny_all():
    """Problem B: empty frozen S1 must not disable the allowlist."""
    selected = [{"idnumber": "GI_C1", "evidence": ["Alpha"]}]
    out = apply_policy(
        selected=selected,
        fragment_text="Alpha beta",
        policy="V2_ANCHORED",
        response_valid=True,
        allowed_candidates=[],
    )
    assert out["accepted_ids"] == []
    assert out["rejected_response"] is False
    assert out["decisions"][0]["status"] == "INVALID_COMPETENCY_ID"


def test_v2_anchored_none_allowlist_is_fail_closed():
    """Problem B: None must not mean unrestricted under V2_ANCHORED."""
    selected = [{"idnumber": "GI_C1", "evidence": ["Alpha"]}]
    out = apply_policy(
        selected=selected,
        fragment_text="Alpha beta",
        policy="V2_ANCHORED",
        response_valid=True,
        allowed_candidates=None,
    )
    assert out["accepted_ids"] == []
    assert out["decisions"][0]["status"] == "INVALID_COMPETENCY_ID"


def test_freeze_allowlist_never_returns_none():
    from moodle_competency.research_evidence_policies import freeze_allowlist

    assert freeze_allowlist(None) == []
    assert freeze_allowlist([]) == []
    assert freeze_allowlist({"b", "a"}) == ["a", "b"]
