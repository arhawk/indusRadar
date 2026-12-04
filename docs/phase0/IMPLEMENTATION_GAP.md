# IMPLEMENTATION_GAP — master V1.0 vs repo

**Master:** [`architecture-master-v1.md`](./architecture-master-v1.md)  
**Inventory:** [`CURRENT_ARCHITECTURE.md`](./CURRENT_ARCHITECTURE.md)  
**Reuse order:** [`REUSE_PLAN.md`](./REUSE_PLAN.md)

Gap severity: **P0** blocks master Phase 1–3 · **P1** needed for trustworthy Jev/GPT · **P2** polish / later phases.

---

## Phase 0 (this slice) — status

| Master Phase 0 deliverable | Status |
|---|---|
| Inspect existing project (no rewrite) | Done |
| `CURRENT_ARCHITECTURE.md` | Done (store + repo `docs/phase0/`) |
| `IMPLEMENTATION_GAP.md` | Done |
| `REUSE_PLAN.md` | Done |
| Jev env bootstrap (`JEV_API_KEY`) | Done (adapter stub + viewer/CLI) |

**Out of scope here:** J01–J10 implementations, LaunchAgents, full GPT upgrade path.

---

## Gaps by master section

### §2 Layers / §13 directory

| Gap | Sev | Notes |
|---|---|---|
| No `normalizers/`, `deduplication/`, `entities/` packages | P1 | Logic lightly embedded in collectors/persist |
| No `jev/` task registry / tests / eval harness | P0→P1 | Adapter stub only; Phase 3 work |
| No `gpt/` package separate from DeepSeek client | P1 | Rename/split when GPT path formalizes |
| No `rules/` beyond `quality.py` | P1 | Risk score formulas (§7) missing |
| DB missing `jev_results`, `gpt_analyses`, `event_evidence`, `research_theses`, `index_definitions` (as first-class) | P1 | Extend models incrementally |

### §3–§5 Jev

| Gap | Sev | Notes |
|---|---|---|
| Real Jev HTTP/SDK details | P0 | `JEV_MODEL=jev-latest` (TypeSafe alias; pin `jev-1.14.0`/`jev-1.13.0` in prod); confirm `JEV_BASE_URL` + auth against install |
| J01–J10 registry, labels, versions, schemas | P0 (Phase 3) | Not started |
| UNKNOWN / confidence / validation pipeline | P1 | Stub result envelope only |
| Human review queue + eval sets | P2 | |

### §4 Evidence system

| Gap | Sev | Notes |
|---|---|---|
| Evidence Grade / Event Status / Impact / Completeness enums | P1 | Migrate from A–E letters carefully |
| FACT / INFERENCE / RUMOR / UNKNOWN / CONFLICTED on outputs | P1 | Principle A not enforced end-to-end |

### §6 Daily report indicators

| Area | Current | Gap |
|---|---|---|
| §6.2 Market core (NDX/NVDA/SOX/SMH, AI sentiment, yields, DXY, northbound, custom indices) | Largely via `market_core` + §2 viz | Tickers/completeness polish; Jev Choice for sentiment label optional |
| §6.1 Narrative conclusions | Template / LLM prose | Needs Jev labels + GPT upgrade gating |
| §6.3 Industry facts (800G, 1.6T, HBM, capex, export control, tenders, …) | Sparse / missing collectors | Large Phase 1–2 gap |
| §6.4 Primary portfolio tracking | Entities in YAML | Daily signal fields + Jev/GPT not wired |

### §7 Risk scores

Python feature → Jev dims → Python 0–10 → GPT explain: **not built** (P1).

### §8 Weekly

Weekly generator exists but does not match master §8.1–8.11 depth (P1/P2).

### §9 Research thesis registry

Fixed remark pool exists in watchlist notes; no thesis registry status machine (P1).

### §11–§12 Schema / QC

No per-task JSON Schema validation or Jev confusion-matrix eval (P1).

### §14 later phases

| Master phase | Repo reality |
|---|---|
| 1 Quant engine | Partially done (reuse) |
| 2 News/filings | Partially done (RSS/SEC/official); tenders/cninfo P2 |
| 3 Jev engine | Stub only |
| 4 Event DB + GPT deep | Events table + DeepSeek extract; not gated |
| 5–6 Daily/weekly master-complete | Template daily + thin weekly |

### §15–§16 Schedule / cost

Cron hint only; no graded Jev-vs-GPT routing (P2).

### §18 hard rules — compliance snapshot

| Rule | Today |
|---|---|
| Don’t rewrite blindly | Honored |
| Numbers from Python | Mostly honored |
| No inventing missing market data | Honored (missing markers) |
| Model API down → collect/metrics still run | Honored (LLM + Jev soft-fail) |
| Traceable conclusions | Partial |

---

## Immediate risks / decisions for Zhao

1. **Confirm real Jev base URL, auth header shape, and Choice/Score/Noul payload** — placeholders in `.env.example` until then.
2. Decide whether DeepSeek remains the “GPT layer” or a separate GPT provider is required.
3. Prefer extending SQLite tables over a greenfield DB for Phase 1–3.
