# Optical metrics MVP — test report

**Date:** 2026-12-14  
**Scope:** Daily 光模块四项指标（800G / 1.6T / CapEx / 砍单·延期）  
**GPT layer:** DeepSeek via `INDUSRADAR_LLM_*` (not OpenAI)

## What was verified

| Area | Test module | Result intent |
|---|---|---|
| Quote parse + no cross-group average | `tests/test_optical_metrics_mvp.py::test_parse_quote_and_group_no_cross_average` | Groups stay separate |
| Comparable change % | `test_comparable_change_same_group_only` | Same group only |
| CapEx YoY | `test_capex_yoy_qoq` | Prior period → YoY |
| Cut window incomplete ≠ NOT_FOUND | `test_cut_window_incomplete_not_not_found` | Status `INCOMPLETE` |
| 1.6T amount null unless disclosed | `test_orders_1p6t_amount_only_when_disclosed` | Null + explicit amount coexist |
| Raw docs survive compute | `test_compute_optical_from_docs_preserves_raw` | `raw_documents` unchanged |
| Quote upsert idempotent | `test_content_hash_dedupe_quotes` | Unique key update |

Run:

```bash
make test
# or
.venv/bin/python -m pytest tests/test_optical_metrics_mvp.py tests/test_industry_hard.py tests/test_phase5_daily.py -q
```

**Local run (2026-12-14):** `14 passed` for the suites above.

## Architecture notes

- Document = `raw_documents` (models never overwrite).
- Event = `events` + evidence; J04 runs for optical/order-ish docs.
- Metric = `optical_price_observations` + `capex_observations` + `industry_hard_observations`.
- Orchestrator: existing `run_daily_pipeline` → collect → metrics → `compute_industry_hard` (includes optical) → events → report.

## Honest gaps

- Free continuous 800G ASP series still usually absent → `NOT_AVAILABLE` is success, not failure.
- CapEx numbers only appear when SEC/IR text contains labeled `$… billion` CapEx language.
- Mock LLM results must not be written into formal `output/daily` (CI uses empty keys / `use_llm=False`).
