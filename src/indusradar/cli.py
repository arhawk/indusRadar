"""indusRadar CLI — Phase 0: doctor, mock collect, viewer."""

from __future__ import annotations

import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from indusradar import BRAND
from indusradar.collectors.mock import MockMarketCollector, MockNewsCollector
from indusradar.config_loader import load_watchlist
from indusradar.db.session import get_session, init_db
from indusradar.doctor import run_doctor
from indusradar.persist import upsert_market_observations, upsert_news_documents
from indusradar.settings import get_settings

app = typer.Typer(add_completion=False, no_args_is_help=True, help=f"{BRAND} local research CLI")
console = Console()


@app.command()
def doctor() -> None:
    """Check Python, config, database, and LLM env (never prints secrets)."""
    report = run_doctor()
    table = Table(title=f"{report.brand} doctor")
    table.add_column("Check")
    table.add_column("OK")
    table.add_column("Detail")
    for c in report.checks:
        table.add_row(c.name, "yes" if c.ok else "NO", c.detail)
    console.print(table)
    if not report.ok:
        raise typer.Exit(code=1)


@app.command("collect-mock")
def collect_mock(
    trade_date: str = typer.Option(
        None,
        "--date",
        help="Trade date YYYY-MM-DD (default: last weekday UTC approximation)",
    ),
) -> None:
    """Run offline mock market + news collectors and write SQLite."""
    settings = get_settings()
    init_db(settings)
    watchlist = load_watchlist(settings.watchlist_path)

    if trade_date:
        day = date.fromisoformat(trade_date)
    else:
        day = date.today()
        while day.weekday() >= 5:
            day -= timedelta(days=1)

    market_rows = MockMarketCollector().collect(day, day, watchlist)
    news_rows = MockNewsCollector().collect(day, day, watchlist)

    with get_session(settings) as session:
        n_m = upsert_market_observations(session, market_rows)
        n_n = upsert_news_documents(session, news_rows)

    console.print(
        f"[green]{BRAND}[/green] mock collect {day.isoformat()}: "
        f"market+={n_m} (total {len(market_rows)}), news+={n_n} (total {len(news_rows)}) "
        f"[dim]provider=mock[/dim]"
    )


@app.command()
def viewer(
    port: int = typer.Option(8501, help="Streamlit port"),
) -> None:
    """Launch the tiny local Streamlit viewer."""
    app_path = Path(__file__).resolve().parent / "viewer" / "app.py"
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(app_path),
        "--server.port",
        str(port),
        "--server.headless",
        "true",
    ]
    console.print(f"Starting {BRAND} viewer on http://127.0.0.1:{port}")
    raise typer.Exit(code=subprocess.call(cmd))


def main() -> None:
    app()


if __name__ == "__main__":
    main()
