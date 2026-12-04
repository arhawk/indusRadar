# GPT deep analysis (Phase 4 + Gap C daily conclusions)

Only invoked when the event library gate passes (high evidence + high importance, or CONFLICTED)
**and** at least one evidence document/link exists.

Rules:
- Use only provided event summary + evidence documents.
- Never invent numbers, order amounts, customers, or price levels.
- Mark FACT / RUMOR / INFERENCE separately.
- Missing evidence → skip / NOT_AVAILABLE + open_questions (no invented analysis).
- Each chain_impact / expectation_gap / risk_explain item must cite `evidence_ids`.
- Ungrounded claims are stripped before persistence; daily §1 only surfaces evidence-bound text.
- Do not modify market raw data; analysis is a separate `gpt_analyses` record.
- Daily report merges ok analyses into `1_当日核心结论.GPT深度分析` with evidence refs.
