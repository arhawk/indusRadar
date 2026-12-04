# indusRadar

Local research assistant for compute / semiconductor / optical-module **daily & weekly** drafts. Human review required. Not investment advice; not a trading system.

## Setup

```bash
cd ~/gh/indusRadar
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
# Set INDUSRADAR_LLM_API_KEY for DeepSeek (same idea as GNI’s GNI_LLM_*).
# Set JEV_API_KEY to your OpenCode Console key for SystemOne (optional; soft-fail if missing):
# Docs: https://opencode.ai/docs/console/api/inference
#   indusradar configure-jev          # opens .env on Mac
#   or Streamlit viewer → Settings · Jev API key
```

## Full flow

```bash
indusradar doctor
indusradar collect --date 2026-12-01 --lookback 5
indusradar metrics --date 2026-12-01
indusradar extract-events --date 2026-12-01
indusradar generate-daily --date 2026-12-01
indusradar generate-weekly --week 2026-W49
# or one-shot:
indusradar run-daily --date 2026-12-01
indusradar run-weekly --week 2026-W49
indusradar cron-hint   # crontab / calendar hints (no LaunchAgents)
indusradar sync-index-defs  # upsert config/index_definitions.yaml → DB
indusradar viewer      # http://127.0.0.1:8501
```

Outputs: `output/daily/*.md|docx|pdf`, `output/weekly/*.md|docx|pdf`.
Daily/weekly chapters follow `template_original/算力_半导体_光模块投研日报与周报.docx`
(human-readable slots; missing → 暂无可靠公开数据). Macro prefers FRED CSV, with
labeled Yahoo proxies when FRED lags/unreachable.
Data dictionary: `docs/DATA_DICTIONARY.md`. Schedule: `docs/SCHEDULE.md`.
Viewer **Reports** tab lists files, previews Markdown, and offers Markdown / PDF download
(PDF via LibreOffice from DOCX when missing).

## Phases

| Phase | Status |
|---|---|
| 0 Skeleton / mock / doctor / viewer | Done |
| 0b Master V1.0 Phase 0 docs + Jev adapter/env scaffold | Done (`docs/ARCHITECTURE.md`, `docs/phase0/`, `src/indusradar/jev/`) |
| 1 Real collectors (yfinance, AKShare/BaoStock, FRED, RSS) | Done (verified live; AKShare often rate-limited → BaoStock) |
| 1b Official SEC / FR-BIS / MIIT / BIS HTML | Done (live collect 2026-12-02; see source_health) |
| 1c 北向收盘汇总 (East Money HSGT history + kamt) | Done (deal amt always; net only when API returns) |
| 2 Metrics + DeepSeek events + quality gates | Done |
| 3 Daily DOCX/Markdown | Done (template slots; missing ≠ LLM fill) |
| 4 Weekly + cron hint | Done |
| Master Phase 3 Jev J01–J10 | Not started (adapter stub only) |
| P2 cninfo / CCGP / paid price DBs | Not started (testing/disabled) |

## Boundaries

- Free-first data; post-close daily. Unverified index tickers stay disabled.
- LLM never invents numbers; missing → labeled in report.
- No auth. Secrets only in `.env` (gitignored).
