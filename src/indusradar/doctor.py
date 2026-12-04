"""Environment / config health checks — never print secrets."""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import text

from indusradar import BRAND, __version__
from indusradar.config_loader import load_sources, load_watchlist
from indusradar.db.session import get_session, init_db
from indusradar.schemas import DoctorCheck, DoctorReport
from indusradar.settings import Settings, get_settings


def run_doctor(settings: Settings | None = None) -> DoctorReport:
    settings = settings or get_settings()
    checks: list[DoctorCheck] = []

    py_ok = sys.version_info >= (3, 11)
    checks.append(
        DoctorCheck(
            name="python",
            ok=py_ok,
            detail=f"{sys.version.split()[0]} (need >=3.11)",
        )
    )

    wl_path = Path(settings.watchlist_path)
    try:
        wl = load_watchlist(wl_path)
        eq_n = len(wl.enabled_equities())
        checks.append(
            DoctorCheck(
                name="watchlist",
                ok=True,
                detail=f"{wl_path.name}: {eq_n} enabled equities, {len(wl.entities)} entities",
            )
        )
    except Exception as exc:  # noqa: BLE001 — surface in doctor
        checks.append(DoctorCheck(name="watchlist", ok=False, detail=str(exc)))

    src_path = Path(settings.sources_path)
    try:
        sources = load_sources(src_path)
        enabled = sum(1 for s in sources.sources if s.enabled)
        checks.append(
            DoctorCheck(
                name="sources",
                ok=True,
                detail=f"{src_path.name}: {enabled}/{len(sources.sources)} enabled",
            )
        )
    except Exception as exc:  # noqa: BLE001
        checks.append(DoctorCheck(name="sources", ok=False, detail=str(exc)))

    try:
        init_db(settings)
        with get_session(settings) as session:
            session.execute(text("SELECT 1"))
        checks.append(
            DoctorCheck(name="database", ok=True, detail=f"ok ({settings.database_url})")
        )
    except Exception as exc:  # noqa: BLE001
        checks.append(DoctorCheck(name="database", ok=False, detail=str(exc)))

    llm_ok = settings.llm_provider == "deepseek"
    if settings.llm_configured:
        detail = f"provider={settings.llm_provider} model={settings.llm_model} key=set"
    else:
        detail = (
            f"provider={settings.llm_provider} model={settings.llm_model} "
            "key=not configured (ok for Phase 0 mock)"
        )
    checks.append(DoctorCheck(name="llm", ok=llm_ok, detail=detail))

    # Jev missing key must NOT fail doctor / collect / metrics (master §18.15).
    if settings.jev_configured:
        jev_detail = (
            f"base_url={settings.jev_base_url} "
            f"model={settings.jev_model or '(unset)'} key=set"
        )
    else:
        jev_detail = (
            "JEV_API_KEY not configured — set in .env "
            "(viewer Settings or `indusradar configure-jev`); "
            "collect/metrics still OK"
        )
    checks.append(DoctorCheck(name="jev", ok=True, detail=jev_detail))

    checks.append(
        DoctorCheck(
            name="version",
            ok=True,
            detail=f"{BRAND} {__version__}",
        )
    )

    return DoctorReport(brand=BRAND, ok=all(c.ok for c in checks), checks=checks)
