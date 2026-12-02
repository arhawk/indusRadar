# indusRadar

Local research assistant for compute / semiconductor / optical-module **daily & weekly** drafts. Human review required. Not investment advice; not a trading system.

Phase 0 (this tree): offline skeleton — schemas, SQLite, mock collect, `doctor`, tiny Streamlit viewer.

## Setup

```bash
cd ~/gh/indusRadar
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
# Optional later: set INDUSRADAR_LLM_API_KEY for DeepSeek (same idea as GNI’s GNI_LLM_*).
```

## Commands

```bash
indusradar doctor
# or: python -m indusradar doctor

indusradar collect-mock --date 2026-12-01
indusradar viewer          # http://127.0.0.1:8501
pytest
```

## Layout

- `src/indusradar/` — package
- `config/` — watchlist + source registry
- `docs/CURSOR_EXECUTION_PLAN.md` — confirmed plan
- `data/` — local SQLite (gitignored)

## Boundaries

- Free-first data sources; post-close daily (real collectors = Phase 1).
- LLM never invents numbers; missing → “暂无可靠公开数据”.
- No auth in v1. No git secrets.
