# Original Scientific LLM Prompts

This directory preserves the exact prompts, JSON schemas, and decoding policies used across the December 2026 AARECO experiments.

| File | Experiments | Prompt Functions / Schemas | Default Decoding Parameters |
|---|---|---|---|
| `joint_and_twostage.py` | Table 3 (UTC417 Joint `J_Q_1024` vs. Two-Stage `T_Q_512_512`, repair, factorial) | `SYSTEM`, `SHARED`, `joint_prompt`, `s1_prompt`, `s2_prompt`, `repair_prompt`, `generic_reextract_prompt`, `factorial_prompt` | `qwen3.5:4b`, `temperature=0`, `think=false`, `num_predict=1024` (Joint) / `512+512` (Two-Stage) |
| `evidence_recovery_prompts.py` | Table 3 / P6 (UTC417 recovery & 76-fragment targeted refresh `T` / `R`) | `build_e0_evidence_prompt`, `build_e2_extract_only_prompt`, `extract_only_reminders`, `legacy_decision_reminders` | `qwen3.5:4b`, `temperature=0`, `think=false`, `num_predict=2048` |
| `oatutor_prompts.py` | Table 5 (OATutor College Algebra, Elementary Algebra, Intro Statistics; `B4`, `B5`, `C2`, `C3`) | `SYSTEM_QUOTE`, `SYSTEM_SPAN`, `QUOTE_SCHEMA`, `build_oatutor_messages`, `decode_quote_response` | `qwen3.5:4b`, `temperature=0`, `seed=17`, `num_ctx=8192`, `num_predict=600`, `top_p=1`, `top_k=20`, `repeat_penalty=1.0`, `think=false` |
