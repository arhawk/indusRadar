# indusRadar

Local research assistant for compute / semiconductor / optical-module **daily & weekly** drafts. Human review required. Not investment advice; not a trading system.

## Quick start

```bash
cd ~/gh/indusRadar
make setup          # venv + deps + .env
# edit .env → INDUSRADAR_LLM_API_KEY（可选 JEV_API_KEY）
make doctor
make daily          # 完整日报；指定日: make daily DATE=2026-12-01
make weekly         # 周报；指定周: make weekly WEEK=2026-W49
make viewer         # http://127.0.0.1:8501
```

| 常用 | 说明 |
|---|---|
| `make help` | 列出全部封装目标 |
| `make regen` | 不重新采集，用库内数据重出日报 |
| `make mock` | 离线 mock + 无 LLM 日报（冒烟） |
| `make test` | pytest |
| `make env` | 配置 / 打开 `.env`（Jev key） |

底层仍是 Typer CLI；不想用 make 时：

```bash
./scripts/ir run-daily --date 2026-12-01
./scripts/ir run-weekly --week 2026-W49
./scripts/ir cron-hint
```

输出：`output/daily/*.md|docx|pdf`、`output/weekly/*.md|docx|pdf`。  
章节对齐 `template_original/算力_半导体_光模块投研日报与周报.docx`；缺数 → 暂无可靠公开数据。  
字典：`docs/DATA_DICTIONARY.md` · 调度：`docs/SCHEDULE.md`。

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
| Master Phase 3 Jev J01–J10 | Done (registry + adapter; soft-fail without key) |
| P2 cninfo / CCGP | Done (enabled/testing in sources) |
| Optical metrics MVP (800G / 1.6T / CapEx / 砍单窗口) | Done — see `config/optical_metrics.yaml`, `docs/OPTICAL_METRICS_MVP_TEST_REPORT.md` |

## Optical metrics MVP

Daily §3「光模块」四问由 Python 计算 + 事件库回答（GPT/DeepSeek 不写原始数）：

1. 公开报价有没有变化？→ `optical_price_observations` / `optical_800g_quote`
2. 有没有新的订单或客户验证证据？→ 1.6T 事件窗口（确认/媒体/传闻）
3. 海外 CapEx 指引有没有变化？→ `capex_observations` + CapEx 事件
4. 有没有新增砍单或延期证据？→ 24h/7d/30d；采集失败 → `INCOMPLETE`（不是 NOT_FOUND）

Collectors: `company_ir`, `optical_quote`, extended `sec_edgar` excerpts. Keys: `INDUSRADAR_LLM_API_KEY`, `JEV_API_KEY`.

## Boundaries

- Free-first data; post-close daily. Unverified index tickers stay disabled.
- LLM never invents numbers; missing → labeled in report.
- No auth. Secrets only in `.env` (gitignored).
