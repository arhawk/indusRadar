# Schedule & calendar hints

Architecture master §15. **No LaunchAgents / boot login items** — document crontab (or container cron) only.

## Calendars

| Market | Timezone | Rule |
|---|---|---|
| A-share (CN) | `Asia/Shanghai` | Collect after CN close + buffer |
| US equities / macro | `America/New_York` | Independent session; may still be partial at CN 18:30 |

Do **not** assume CN and US finish the same wall-clock day together.

## Suggested crontab (Asia/Shanghai shell clock)

Print the same block anytime:

```bash
indusradar cron-hint
```

| When | Command | Intent |
|---|---|---|
| Weekdays 18:30 | `make daily` | Post–A-share close daily |
| Tue–Sat 06:30 | `make regen` | Optional US refresh from stored + late bars |
| Saturday 10:00 | `make weekly` | Weekly from stored daily/events (no market re-collect) |

等价 CLI：`./scripts/ir run-daily` / `./scripts/ir run-daily --no-collect` / `./scripts/ir run-weekly`。

Paths / venv in the hint are examples — edit for your machine. Logs under `data/cron-*.log`.

## Config mirror

`config/sources.example.yaml` → `schedule.*`:

- `timezone`, `daily_cron`, `daily_us_refresh_cron`, `weekly_cron`
- `calendar.cn_market` / `calendar.us_market`
- `launch_agents: false`

## Soft-fail policy

Missing LLM / Jev keys: collect + Python metrics still run; report slots stay honest (`NOT_AVAILABLE` / soft-skip).
