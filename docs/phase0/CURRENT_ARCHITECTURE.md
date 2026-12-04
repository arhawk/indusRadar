# CURRENT_ARCHITECTURE — indusRadar vs master V1.0

**As of:** 2026-12-04 (Asia/Shanghai)  
**Repo branch inspected:** `cursor/jev-phase0-bootstrap-2230` (off `cursor/daily-market-viz-da2e`)  
**Master:** [`architecture-master-v1.md`](./architecture-master-v1.md) · repo mirror `docs/ARCHITECTURE.md`  
**Open PRs reused:** [#1](https://github.com/arhawk/indusRadar/pull/1) close fallbacks · [#2](https://github.com/arhawk/indusRadar/pull/2) viewer reports-only · [#3](https://github.com/arhawk/indusRadar/pull/3) market-core + daily §2 viz

This is an inventory of **what exists today**. Gaps and reuse sequencing live in sibling docs.

---

## 1. Runtime shape

| Piece | Current |
|---|---|
| Package | `src/indusradar` · CLI `indusradar` · Streamlit viewer |
| Config | `config/watchlist.yaml`, `config/sources.example.yaml` · pydantic-settings `INDUSRADAR_*` |
| Secrets | `.env` (gitignored) · `.env.example` |
| DB | SQLite + SQLAlchemy: market/macro obs, raw docs, events, metrics, board sentiment, reports, source_health |
| LLM (GPT-role today) | DeepSeek via `llm/deepseek.py` (`INDUSRADAR_LLM_*`) for event extract / report prose |
| Jev | **Scaffold only** — `src/indusradar/jev/` adapter + env helpers (this Phase 0 slice) |
| Outputs | `output/daily|weekly` MD/DOCX/PDF · viewer folds daily §2 market-core charts |

No LaunchAgents; local Makefile / CLI only (Zhao preference).

---

## 2. Master eight layers → current modules

| Master layer (§2.1) | Current mapping | Maturity |
|---|---|---|
| 1 Data sources | `config/sources.example.yaml` + watchlist equities/indices/entities | Partial catalog |
| 2 Collectors | `collectors/*` adapters (yfinance, AKShare, BaoStock, FRED, RSS, SEC, East Money HSGT/kline, Yahoo chart, official_policy, mock) + `pipeline.py` | Strong for market/macro/news P0–P1 |
| 3 Normalize / dedupe | Light: schemas + persist; no dedicated normalizers/dedup package | Thin |
| 4 Python metrics | `metrics.py`, `market_core.py`, basket/index helpers, northbound snapshot | Daily bars + AI sentiment + §2 viz solid |
| 5 Jev judgment | `jev/adapter.py` Choice/Score/Noul **stubs**; no J01–J10 registry | Bootstrap |
| 6 GPT research | DeepSeek client + `events.py` + report LLM paths | Present but not master “upgrade-only” gating |
| 7 Rules / QC | `quality.py` (basic evidence gates) | Minimal |
| 8 Reports / UI | `reports/daily.py`, `weekly.py`, render/pdf, Streamlit reports viewer | Daily template slots + §2 viz; weekly thinner |

Data flow today (approx):  
`collect → SQLite → metrics/market_core → (optional DeepSeek events) → daily/weekly artifacts → viewer`

Master target flow (§2.2) inserts **Jev before GPT** and stores model outputs as separate records — not yet implemented.

---

## 3. What PR #1 / #2 / #3 already give us

- **#1** — Yahoo chart + East Money kline close fallbacks (robust OHLC when primary path lags).
- **#2** — Viewer stripped to Reports-only (no dashboard clutter).
- **#3** — `market_core` derived layer + Altair six-region viz folded into daily report §2.

Do **not** rewrite these; extend.

---

## 4. Evidence & schemas (partial)

- `schemas.EvidenceLevel` A–E (legacy letter grades) — master §4 uses richer Evidence Grade / Event Status / Impact / Completeness enums.
- Events from DeepSeek coerced in `events.py`; quality gate is coarse.
- No `jev_results` / `gpt_analyses` / `research_theses` tables yet (master §10).

---

## 5. Scheduling

- `schedule_jobs.py` + `cron-hint` only. No LaunchAgents (by design for now).

---

## 6. Soft-fail policy (already aligned with master §18.15)

- Missing LLM key: doctor OK; extract-events exits with clear message.
- Missing `JEV_API_KEY`: doctor OK; `JevAdapter` returns `validation_status=not_configured`; collect/metrics unaffected.
- Viewer / `indusradar configure-jev` surface local `.env` configuration without committing secrets.
