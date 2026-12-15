"""SQLite engine / session helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from indusradar.db.models import Base
from indusradar.settings import Settings, get_settings

_ENGINE: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None

# Lightweight additive migrations for existing SQLite files (create_all won't ALTER).
_DAILY_METRIC_EXTRAS: tuple[tuple[str, str], ...] = (
    ("previous_close", "FLOAT"),
    ("return_1d", "FLOAT"),
    ("source", "VARCHAR(64)"),
    ("is_partial", "BOOLEAN DEFAULT 0"),
    ("data_status", "VARCHAR(32) DEFAULT 'available'"),
    ("fetched_at", "DATETIME"),
)

_MARKET_OBS_EXTRAS: tuple[tuple[str, str], ...] = (
    ("previous_close", "FLOAT"),
    ("return_1d", "FLOAT"),
    ("data_status", "VARCHAR(32)"),
    ("constituent_coverage", "FLOAT"),
    ("methodology_version", "VARCHAR(32)"),
)

_BOARD_SENTIMENT_EXTRAS: tuple[tuple[str, str], ...] = (
    ("mean_pct", "FLOAT"),
    ("decline_ratio", "FLOAT"),
    ("decline_n", "INTEGER DEFAULT 0"),
    ("extreme_n", "INTEGER DEFAULT 0"),
)

_RAW_DOCUMENT_EXTRAS: tuple[tuple[str, str], ...] = (
    ("content", "TEXT"),
    ("source_name", "VARCHAR(256)"),
    ("document_type", "VARCHAR(32) DEFAULT 'news'"),
    ("url_hash", "VARCHAR(64)"),
    ("body_hash", "VARCHAR(64)"),
    ("reprint_of_hash", "VARCHAR(64)"),
    ("raw_metadata_json", "TEXT DEFAULT '{}'"),
)

_EVENT_EXTRAS: tuple[tuple[str, str], ...] = (
    ("event_type", "VARCHAR(64)"),
    ("primary_topic", "VARCHAR(64)"),
    ("event_status", "VARCHAR(32)"),
    ("evidence_grade", "VARCHAR(8)"),
    ("evidence_completeness", "VARCHAR(8)"),
    ("impact_level", "VARCHAR(8)"),
    ("impact_direction", "VARCHAR(32)"),
    ("importance_score", "FLOAT"),
    ("first_seen_at", "DATETIME"),
    ("last_updated_at", "DATETIME"),
    ("cluster_key", "VARCHAR(128)"),
    ("jev_summary_json", "TEXT DEFAULT '{}'"),
    ("gpt_upgraded", "BOOLEAN DEFAULT 0"),
)

_CAPEX_EXTRAS: tuple[tuple[str, str], ...] = (
    ("period_type", "VARCHAR(16)"),
    ("fiscal_period", "VARCHAR(32)"),
    ("capex_definition", "VARCHAR(128)"),
    ("reported_value", "FLOAT"),
    ("reported_unit", "VARCHAR(32)"),
    ("source_document_id", "VARCHAR(64)"),
    ("source_excerpt", "TEXT"),
    ("extraction_method", "VARCHAR(64)"),
    ("change_status", "VARCHAR(32)"),
    ("includes_finance_leases", "VARCHAR(16)"),
    ("account_label_raw", "VARCHAR(256)"),
    ("account_type", "VARCHAR(32)"),
    ("verification_status", "VARCHAR(32)"),
    ("evidence_status", "VARCHAR(32)"),
    ("guidance_as_of", "DATE"),
)

_OPTICAL_PRICE_EXTRAS: tuple[tuple[str, str], ...] = (
    ("quote_type", "VARCHAR(64)"),
    ("quantity", "FLOAT"),
    ("region", "VARCHAR(64)"),
    ("trade_terms", "VARCHAR(64)"),
)


def _ensure_sqlite_parent(url: str) -> None:
    if url.startswith("sqlite"):
        # sqlite+pysqlite:///./data/foo.db  or  sqlite:///./data/foo.db
        raw = url.split("///", 1)[-1]
        if raw and raw != ":memory:" and not raw.startswith("file:"):
            Path(raw).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)


def get_engine(settings: Settings | None = None, *, url: str | None = None) -> Engine:
    global _ENGINE, _SessionLocal
    settings = settings or get_settings()
    db_url = url or settings.database_url
    if _ENGINE is not None and url is None:
        return _ENGINE

    _ensure_sqlite_parent(db_url)
    engine = create_engine(db_url, future=True)

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _connection_record):  # type: ignore[no-untyped-def]
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        # Concurrent viewer + CLI: WAL allows readers during a writer wait.
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=60000")
        cursor.close()

    if url is None:
        _ENGINE = engine
        _SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    return engine


def init_db(settings: Settings | None = None, *, url: str | None = None) -> Engine:
    engine = get_engine(settings, url=url)
    Base.metadata.create_all(engine)
    _ensure_sqlite_columns(engine)
    return engine


def _ensure_sqlite_columns(engine: Engine) -> None:
    """Add newly introduced columns on existing SQLite DBs without wiping data."""
    if not str(engine.url).startswith("sqlite"):
        return
    with engine.begin() as conn:
        _alter_missing(conn, "daily_metrics", _DAILY_METRIC_EXTRAS)
        _alter_missing(conn, "market_observations", _MARKET_OBS_EXTRAS)
        _alter_missing(conn, "board_sentiment", _BOARD_SENTIMENT_EXTRAS)
        _alter_missing(conn, "raw_documents", _RAW_DOCUMENT_EXTRAS)
        _alter_missing(conn, "events", _EVENT_EXTRAS)
        _alter_missing(conn, "capex_observations", _CAPEX_EXTRAS)
        _alter_missing(conn, "optical_price_observations", _OPTICAL_PRICE_EXTRAS)


def _alter_missing(conn, table: str, extras: tuple[tuple[str, str], ...]) -> None:
    existing = {
        row[1] for row in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
    }
    if not existing:
        return
    for col, ddl in extras:
        if col not in existing:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))


@contextmanager
def get_session(settings: Settings | None = None, *, url: str | None = None) -> Iterator[Session]:
    global _SessionLocal
    if url is not None:
        engine = get_engine(settings, url=url)
        factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
        session = factory()
    else:
        get_engine(settings)
        assert _SessionLocal is not None
        session = _SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def reset_engine_cache() -> None:
    """Test helper — drop cached engine between cases."""
    global _ENGINE, _SessionLocal
    if _ENGINE is not None:
        _ENGINE.dispose()
    _ENGINE = None
    _SessionLocal = None
