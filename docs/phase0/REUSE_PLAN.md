# REUSE_PLAN — build on PR #1/#2/#3, do not rewrite

**Principle (master §18.1–2):** inspect first; reuse collectors and index math; small vertical slices.

---

## 1. Keep as-is (extend only)

| Asset | Why |
|---|---|
| `collectors/*` + `pipeline.py` | Master layer 2 adapters already exist; add new sources as new modules |
| Close fallbacks (PR #1) | Yahoo chart / EM kline — production hardening |
| Viewer Reports-only (PR #2) | Matches “report surface” not dashboard |
| `market_core.py` + §2 viz (PR #3) | Master §6.2 Python path |
| `metrics.py`, basket helpers | Deterministic numbers |
| SQLite + SQLAlchemy | Master “stage 1 SQLite” |
| DeepSeek client | Temporary GPT-layer until/unless replaced |
| Template daily/weekly render | Slot language + missing markers |
| `.env` / doctor soft-fail pattern | Model §18.15 |

---

## 2. Reuse with light adaptation

| Asset | Next change |
|---|---|
| `schemas.EvidenceLevel` | Map → master Evidence Grade; keep A–E during transition |
| `events.py` | After Jev: classify with J01–J10 first; GPT only on upgraded events |
| `quality.py` | Grow into `rules/` for risk scores (§7) |
| `config/watchlist.yaml` entities | Feed §6.4 portfolio tracker + J10 |
| `investor_notes` / template remarks | Migrate toward §9 thesis registry |
| Streamlit Settings expander | Already writes `JEV_*`; later add doctor status panel |

---

## 3. New modules (additive)

| Module | When | Depends on |
|---|---|---|
| `jev/adapter.py` (done stub) | Phase 0 | `JEV_API_KEY` |
| `jev/registry` + J01–J10 configs | Phase 3 | Real Jev API |
| `jev_results` table | Phase 3 | Adapter |
| `normalizers` / `deduplication` | Phase 1–2 | Collectors |
| Industry price / tender collectors | Phase 1–2 | Source enablement |
| GPT deep-research gate | Phase 4 | Jev importance + evidence |
| Thesis registry | Phase 4–6 | Events + evidence |

---

## 4. Suggested sequence (post–Phase 0)

1. **Confirm Jev install** (URL, auth, Choice/Score/Noul). Fill real defaults; keep soft-fail.
2. **Master Phase 1 leftovers:** industry prices, tender amounts, index ticker completeness — still Python-only.
3. **Master Phase 2 leftovers:** stronger news/announcement normalize + dedupe.
4. **Master Phase 3:** Task registry J01→J10 one task at a time with schemas + eval fixtures; wire `events` pipeline to Jev before DeepSeek.
5. **Phase 4–6:** GPT upgrade path, daily narrative §6.1/§6.3, weekly §8 depth.

Never block collect/metrics on Jev/GPT availability.

---

## 5. Explicit non-goals for the current PR

- Implementing J01–J10 bodies
- LaunchAgents / login items
- Rewriting viewer into a multi-tab dashboard
- Inventing a fake `JEV_API_KEY`
- Replacing market-core viz
