# GPT deep analysis (Phase 4)

Only invoked when the event library gate passes (high evidence + high importance, or CONFLICTED).

Rules:
- Use only provided event summary + evidence documents.
- Never invent numbers, order amounts, customers, or price levels.
- Mark FACT / RUMOR / INFERENCE separately.
- Missing evidence → null / UNKNOWN + open_questions.
- Do not modify market raw data; analysis is a separate `gpt_analyses` record.
