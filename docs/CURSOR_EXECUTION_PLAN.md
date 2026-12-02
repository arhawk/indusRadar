# indusRadar — Cursor Execution Plan

Confirmed by Zhao Leo (2026-12-02, Asia/Shanghai). Plan-only gate cleared; Phase 0 starts after this file.

## 1. Product restatement

indusRadar is a **local research assistant** that collects public market/industry information and drafts Chinese daily/weekly research reports for human review. It is **not** a trading system, broker connector, or multi-agent framework. Numbers come from collectors or deterministic metrics; the LLM never invents prices or missing fields.

## 2. Confirmed decisions

| Topic | Decision |
|---|---|
| Repo | `~/gh/indusRadar` (`arhawk/indusRadar`) |
| Brand / project | **indusRadar** |
| Python package | `indusradar` (importable); CLI `indusradar` / `python -m indusradar` |
| Viewer | Tiny local page in v1 (Streamlit) |
| LLM | DeepSeek via env (`INDUSRADAR_LLM_*`), same pattern as GNI |
| Auth | None |
| Hosting | Local MVP |
| Data sources | Free-first catalog from user upload `indusRader信息源.md` |

## 3. Directory layout

```text
indusRadar/
  src/indusradar/     # package
    cli.py            # doctor, collect (mock), viewer
    settings.py       # pydantic-settings, INDUSRADAR_ prefix
    schemas.py        # core Pydantic models
    config_loader.py  # YAML watchlist + sources
    db/               # SQLAlchemy SQLite
    collectors/       # mock first; real later
    viewer/           # Streamlit local UI
  config/             # watchlist.yaml, sources.example.yaml
  schemas/            # JSON Schema (event)
  prompts/            # report prompts (later phases)
  docs/               # this plan + starter-derived docs as needed
  tests/
  data/               # local sqlite + artifacts (gitignored)
```

## 4. Tech stack (Phase 0)

| Choice | Why |
|---|---|
| Python 3.12+ | Available on this Mac; matches modern typing |
| SQLite + SQLAlchemy | Starter MVP default; no Docker required |
| pydantic / pydantic-settings | Schema + env config (GNI-like) |
| PyYAML | Config load |
| Streamlit | Smallest usable local viewer |
| pytest | Offline acceptance |
| httpx / feedparser / akshare / yfinance / python-docx | Declared for later phases; Phase 0 uses mocks |

## 5. Phase map

| Phase | Goal | Status |
|---|---|---|
| **0** | Skeleton, schemas, SQLite, mock collect, doctor, tiny viewer, tests | **Done** |
| **1** | Real collectors (AKShare / BaoStock / yfinance / FRED / RSS) | In progress → Done |
| **2** | Metrics, LLM event extraction, quality gates | Pending |
| **3** | Daily DOCX/Markdown | Pending |
| **4** | Weekly + schedule | Pending |

## 6. Data-source preferences (locked for later phases)

Free-first, post-close daily: A-share → AKShare (+ BaoStock backup); US → yfinance; macro → FRED; filings → SEC / 巨潮; news → official + professional + industry media. Unverified tickers stay disabled. Full catalog deferred to Phase 1 docs.

## 7. Open items (non-blocking for Phase 0)

- Exact index tickers (SOX, A-share semiconductor, optical basket).
- FRED API key when macro collector lands.
- DeepSeek key required only when LLM analysis lands (doctor reports presence, never prints secret).

## 8. Safety

- Secrets only in `.env` (`INDUSRADAR_LLM_API_KEY`, etc.).
- No auth in v1.
- No invented data; mock collectors are explicitly labeled `provider=mock`.
