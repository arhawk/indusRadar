# indusRadar — local recipes (no LaunchAgents).
# Usage: make help

SHELL := /bin/bash
.DEFAULT_GOAL := help

VENV := .venv
PY := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
IR := $(VENV)/bin/indusradar

# Optional overrides:
#   make daily DATE=2026-12-01
#   make weekly WEEK=2026-W49
#   make regen DATE=2026-12-01
DATE ?=
WEEK ?=
LOOKBACK ?= 7

DATE_FLAG = $(if $(DATE),--date $(DATE),)
WEEK_FLAG = $(if $(WEEK),--week $(WEEK),)

.PHONY: help setup doctor daily weekly regen mock collect metrics viewer dev test \
	cron-hint sync-index jev-list env check

help:
	@printf '%s\n' \
		'indusRadar make targets' \
		'' \
		'  make setup          创建 venv、装依赖、复制 .env' \
		'  make doctor         环境自检' \
		'  make daily          完整日报流水线 (可 DATE=YYYY-MM-DD)' \
		'  make weekly         周报 (可 WEEK=YYYY-Www)' \
		'  make regen          仅用库内数据重出日报 (--no-collect)' \
		'  make mock           离线 mock 采集 + 无 LLM 日报' \
		'  make viewer         Streamlit http://127.0.0.1:8501' \
		'  make test           pytest' \
		'' \
		'  make collect        只采集 (DATE= LOOKBACK=)' \
		'  make metrics        只算指标 (DATE=)' \
		'  make cron-hint      打印 crontab 示例' \
		'  make sync-index     同步 index_definitions → DB' \
		'  make jev-list       列出 Jev 任务' \
		'  make env            打开 .env / 配置 Jev' \
		'' \
		'直接 CLI: ./scripts/ir <subcommand> …' \
		'例: make daily DATE=2026-12-01'

# --- bootstrap ---

setup: $(VENV)/bin/indusradar
	@test -f .env || (cp .env.example .env && echo 'created .env — fill INDUSRADAR_LLM_API_KEY / JEV_API_KEY')
	@echo 'setup OK — next: make doctor'

$(VENV)/bin/python:
	python3.12 -m venv $(VENV) || python3 -m venv $(VENV)

$(VENV)/bin/indusradar: $(VENV)/bin/python pyproject.toml
	$(PIP) install -e '.[dev]'
	@touch $@

check:
	@test -x $(IR) || (echo 'missing venv — run: make setup' >&2; exit 1)

# --- core pipelines ---

doctor: check
	$(IR) doctor

daily: check
	$(IR) run-daily $(DATE_FLAG)

weekly: check
	$(IR) run-weekly $(WEEK_FLAG)

regen: check
	$(IR) run-daily --no-collect $(DATE_FLAG)

mock: check
	$(IR) collect --mock $(DATE_FLAG) --lookback $(LOOKBACK)
	$(IR) generate-daily --no-llm $(DATE_FLAG)

collect: check
	$(IR) collect $(DATE_FLAG) --lookback $(LOOKBACK)

metrics: check
	$(IR) metrics $(DATE_FLAG)

# --- tooling ---

viewer dev: check
	$(PY) -m streamlit run src/indusradar/viewer/app.py \
		--server.address 127.0.0.1 \
		--server.port 8501 \
		--server.headless true \
		--server.runOnSave true

test: check
	$(VENV)/bin/pytest -q

cron-hint: check
	$(IR) cron-hint

sync-index: check
	$(IR) sync-index-defs

jev-list: check
	$(IR) jev-list

env: check
	$(IR) configure-jev
