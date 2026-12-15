# Data dictionary

Canonical field and metric definitions for indusRadar (architecture master §18.3).
Missing values stay `NOT_AVAILABLE` / `unavailable` — never invent numbers.

## Status vocabulary

| Status | Meaning |
|---|---|
| `available` | Verified value present |
| `partial` | Some constituents / fields missing |
| `unavailable` / `MISSING` | No usable observation for the date |
| `NOT_AVAILABLE` | Explicit: no reliable public source / denominator |
| `NOT_DISCLOSED` | Official series stopped disclosing (e.g. northbound net) |

## Market bars (`market_observations` → `daily_metrics`)

| Field | Unit | Source | Notes |
|---|---|---|---|
| `close` | price / index level | provider bar | Prefer non-mock; provider order in `market_quality.PROVIDER_PREF` |
| `previous_close` | same | prior session bar | Missing → no `return_1d` |
| `return_1d` | decimal | Python | `(close/prev)-1`; never invent |
| `pct_change_1d` | percent | Python | `return_1d * 100` |
| `data_status` | enum | Python | available / partial / unavailable |
| `constituent_coverage` | 0–1 | basket/index builders | Incomplete day → skip index level |

## Custom indices (`index_definitions` + calculated levels)

Config: `config/index_definitions.yaml` → table `index_definitions` (§10.9).

| `index_id` | Methodology | Constituents | Base | Notes |
|---|---|---|---|---|
| `cn_optical_module` | `equal_weight_mean_close` | 300308, 300502, 002281 | n/a | Not an official index |
| `us_ai_compute` | `equal_weight_returns` | NVDA, AMD, AVGO | 100 | Chain `I_t=I_(t-1)*(1+R_t)` |

Levels also land in `market_observations` (providers `basket_equal_weight` / `index_equal_weight_returns`) and are mirrored into `calculated_metrics` as `index_level:<index_id>`.

## Board sentiment (`board_sentiment`)

| Field | Unit | Method |
|---|---|---|
| `median_pct` | % | Sample median of constituent `pct_change_1d` |
| `advance_ratio` / `decline_ratio` | 0–1 | Count / valid_n |
| `level` | label | Heuristic vs thresholds in watchlist |
| `data_status` | enum | `partial` when `valid_n < min_valid_n` |

Mirrored metric: `board_sentiment_median:ai_compute_sample` in `calculated_metrics`.

## Macro / northbound

| Series | Unit | Notes |
|---|---|---|
| `HSGT_NORTH_DEAL_AMT` | 万元 | Turnover may exist when net does not |
| `HSGT_NORTH_NET` | 万元 | Day-frequency net often `NOT_DISCLOSED` post ~2024-08 |
| FRED `DGS2` / `DGS10` / `DTWEXBGS` | yield / index | Yahoo proxies labeled when FRED lags |

## Industry hard data (`industry_hard_observations`)

| `field_id` | When available | Else |
|---|---|---|
| `optical_800g_quote` | Verified public quote (also mirrored from `optical_price_observations`) | `NOT_AVAILABLE` |
| `hbm3e_spot_price` | Verified public quote | `NOT_AVAILABLE` |
| `domestic_equipment_tender_amount` | Parsed award amount | `NOT_AVAILABLE` |
| packaging / utilization fields | Verified public | `NOT_AVAILABLE` |

## Optical price observations (`optical_price_observations`)

Explicit 800G (etc.) prices parsed from free public text only.

| Column | Meaning |
|---|---|
| `product_spec` / `channel` / `volume_bucket` | Coarse group keys |
| `quote_type` / `quantity` / `region` / `trade_terms` | Comparability extras (default `unknown` / null) |
| `price` / `currency` / `unit` | Stated quote |
| `previous_price` / `price_change_pct` | Only vs prior **same full group** with known equal `currency`/`region`/`trade_terms`; else null |
| `document_id` | `raw_documents.content_hash` |
| `methodology_version` | From `config/optical_metrics.yaml` (1.3+) |
| `data_status` | `available` when a number was extracted |

Different `trade_terms` / `region` / `currency` are never compared. Unknown trade terms → no change %.

## CapEx observations (`capex_observations`)

Cloud-vendor CapEx actuals / guidance from SEC/IR document text.

| Column | Meaning |
|---|---|
| `ticker` / `period` / `metric_kind` | Company × fiscal period × total/ai/guidance |
| `account_type` | `CASH_CAPEX` / `CAPEX_GUIDANCE` / `LEASE_ADDITIONS` / … |
| `value` | USD billions when labeled in source text; else null |
| `yoy_change` / `qoq_change` | Same account + same period class only; else null / `INVALID_COMPARISON` |
| `guidance_as_of` | Document date for guidance revision history |
| `document_id` | Source `content_hash` — each guidance doc kept separately |

Slot buckets: `cash_actuals` / `guidance_history` / `lease_and_aux` (never mix into cash YoY).

## Optical daily slots (four questions)

| Slot | Answer shape |
|---|---|
| 800G最新报价变动 | `quote_type`/`region`/`trade_terms`; `change_status=UNDETERMINED` without continuous comparable series |
| 1.6T订单传闻/实锤 | `stage` taxonomy; `outlook_items` separate (管理层预期≠订单); `search.ir_doc_hits` (no paid transcripts) |
| 海外大厂资本开支传闻 | `cash_actuals` / `guidance_history` / `lease_and_aux`; missing compare → `UNDETERMINED` |
| 砍单/延期传闻（有/无） | `verification_status` + `independent_source_n`; `NOT_FOUND` only when COMPLETE; ≠确认无风险 |

## Collection quality runs (`collection_quality_runs`)

Per-pipeline snapshot: `sources_expected/succeeded`, `documents_*`, `records_parsed/rejected`, `data_status`, `collection_status`, `missing_reason`.

## Risk scores (daily outline)

Four Python rule scores 0–10 (cut / liquidity / order-cut / hedge) with Jev class + GPT explain only when evidence-linked. No evidence → score section stays `NOT_AVAILABLE`.

## Thesis reviews (`thesis_reviews`)

Weekly statuses: `CONFIRMED` / `WEAKENED` / `INVALIDATED` / `UNCHANGED` / `NEEDS_REVIEW`.
`CONFIRMED` means more supporting evidence this week — not a proven fact.

## Calculated metrics table (`calculated_metrics`, §10.10)

| Column | Meaning |
|---|---|
| `metric_name` | Stable id, e.g. `index_level:us_ai_compute` |
| `metric_date` | As-of date |
| `metric_value` | Float or null |
| `unit` | `index_level` / `pct` / … |
| `calculation_method` | Builder id (provider or heuristic) |
| `methodology_version` | Bump when formula changes |
| `input_refs_json` | Traceable refs to source rows |
| `data_status` | Same vocabulary as above |
