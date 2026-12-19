# Original Scientific LLM Prompts

This directory preserves the exact prompts, JSON schemas, and decoding policies used across the December 2026 AARECO experiments.

| File | Experiments | Prompt Functions / Schemas | Default Decoding Parameters |
|---|---|---|---|
| `joint_and_twostage.py` | Dec 13 Sec. 1 (UTC417 Joint `J_Q_1024` vs. Two-Stage `T_Q_512_512`, repair, factorial) | `SYSTEM`, `SHARED`, `joint_prompt`, `s1_prompt`, `s2_prompt`, `repair_prompt`, `generic_reextract_prompt`, `factorial_prompt` | `qwen3.5:4b`, `temperature=0`, `think=false`, `format="json"`, `num_predict=1024` (Joint) / `512+512` (Two-Stage) |
| `evidence_recovery_prompts.py` | Continuation P6 (76-fragment targeted refresh `J`/`T`/`R`/`DL`) | `build_one_pass_prompt`, `build_e0_evidence_prompt`, `build_e2_extract_only_prompt`, `extract_only_reminders`, `legacy_decision_reminders`, `normalize_selected_objects` | `qwen3.5:4b`, `temperature=0`, `think=false`, `format="json"`, `num_predict=2048` |
| `oatutor_prompts.py` | Dec 13 Sec. 3 & Continuation (OATutor College Algebra, Elementary Algebra, Intro Statistics; `B4`, `B5`) | `SYSTEM_QUOTE`, `SYSTEM_SPAN`, `QUOTE_SCHEMA`, `build_oatutor_messages`, `decode_quote_response` | `qwen3.5:4b`, `temperature=0`, `seed=17`, `num_ctx=8192`, `num_predict=600`, `think=false` |
