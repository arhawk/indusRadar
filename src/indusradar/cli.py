"""indusRadar CLI."""

from __future__ import annotations

import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from indusradar import BRAND
from indusradar.collectors.pipeline import run_collect
from indusradar.db.session import get_session, init_db
from indusradar.doctor import run_doctor
from indusradar.events import extract_events_for_date
from indusradar.metrics import compute_daily_metrics
from indusradar.reports.daily import build_daily_report
from indusradar.reports.render import write_daily_artifacts, write_weekly_artifacts
from indusradar.reports.weekly import build_weekly_report, week_id_for
from indusradar.schedule_jobs import CRON_HINT, last_weekday, run_daily_pipeline, run_weekly_pipeline
from indusradar.settings import REPO_ROOT, get_settings

app = typer.Typer(add_completion=False, no_args_is_help=True, help=f"{BRAND} local research CLI")
console = Console()


def _parse_day(value: str | None) -> date:
    if value:
        return date.fromisoformat(value)
    return last_weekday()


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
    trade_date: str = typer.Option(None, "--date", help="YYYY-MM-DD"),
) -> None:
    """Offline mock collectors."""
    from indusradar.progress import rich_progress_printer

    day = _parse_day(trade_date)
    progress = rich_progress_printer(console)
    progress("stage", "collect", detail=f"mock {day.isoformat()}")
    report = run_collect(day, day, use_mock=True, on_progress=progress)
    _print_collect(report)


@app.command()
def collect(
    trade_date: str = typer.Option(None, "--date", help="End trade date YYYY-MM-DD"),
    lookback: int = typer.Option(7, help="Days back from end date"),
    mock: bool = typer.Option(False, "--mock", help="Use mock collectors"),
) -> None:
    """Collect market / macro / news into SQLite (partial failures OK)."""
    from indusradar.progress import rich_progress_printer

    end = _parse_day(trade_date)
    start = end - timedelta(days=lookback)
    progress = rich_progress_printer(console)
    progress("stage", "collect", detail=f"{start.isoformat()} → {end.isoformat()}")
    report = run_collect(start, end, use_mock=mock, on_progress=progress)
    _print_collect(report)
    if not report.ok:
        raise typer.Exit(code=1)


@app.command()
def metrics(
    trade_date: str = typer.Option(None, "--date", help="YYYY-MM-DD"),
) -> None:
    """Compute daily metrics from stored observations."""
    settings = get_settings()
    day = _parse_day(trade_date)
    init_db(settings)
    with get_session(settings) as session:
        n = compute_daily_metrics(session, day)
    console.print(f"[green]{BRAND}[/green] metrics {day}: wrote/updated batch (+{n} new rows)")


@app.command()
def backfill(
    start: str = typer.Option(..., "--start", help="Start date YYYY-MM-DD"),
    end: str = typer.Option(None, "--end", help="End date YYYY-MM-DD (default: start)"),
    no_collect: bool = typer.Option(
        False, "--no-collect", help="Skip collectors; recompute metrics only"
    ),
    mock: bool = typer.Option(False, "--mock", help="Use mock collectors when collecting"),
) -> None:
    """Dated history backfill: optional collect + per-day metrics/indices/sentiment."""
    from indusradar.backfill import backfill_history

    start_day = date.fromisoformat(start)
    end_day = date.fromisoformat(end) if end else start_day
    result = backfill_history(
        start_day,
        end_day,
        collect=not no_collect,
        use_mock=mock,
    )
    console.print(
        f"[green]{BRAND}[/green] backfill {result['start']} → {result['end']}: "
        f"metrics_days={result['metrics_days']} "
        f"rows_written+={result['metrics_rows_written']}"
    )
    if result["collect"] is not None:
        table = Table(title="collect")
        table.add_column("Source")
        table.add_column("OK")
        table.add_column("Count")
        table.add_column("Error")
        for r in result["collect"]:
            table.add_row(
                r["name"],
                "yes" if r["ok"] else "NO",
                str(r["count"]),
                r["error"] or "",
            )
        console.print(table)


@app.command("extract-events")
def extract_events_cmd(
    trade_date: str = typer.Option(None, "--date", help="YYYY-MM-DD"),
) -> None:
    """Legacy DeepSeek structured event extraction from stored news."""
    settings = get_settings()
    if not settings.llm_configured:
        console.print("[red]INDUSRADAR_LLM_API_KEY not set[/red]")
        raise typer.Exit(code=1)
    day = _parse_day(trade_date)
    init_db(settings)
    with get_session(settings) as session:
        events = extract_events_for_date(session, day, settings=settings)
    console.print(f"[green]{BRAND}[/green] events extracted: {len(events)}")
    for e in events[:10]:
        console.print(f"  - [{e.evidence_level.value}] {e.event_id}: {e.title}")


@app.command("build-events")
def build_events_cmd(
    trade_date: str = typer.Option(None, "--date", help="YYYY-MM-DD"),
    lookback: int = typer.Option(3, help="Lookback days for raw_documents"),
    max_docs: int = typer.Option(80, help="Max documents to consider"),
    no_gpt: bool = typer.Option(False, "--no-gpt", help="Skip GPT deep-analysis gate"),
) -> None:
    """Phase 4: cluster docs → events + evidence; selective GPT (soft-fail without keys)."""
    from indusradar.event_library import build_events_from_documents

    settings = get_settings()
    day = _parse_day(trade_date)
    init_db(settings)
    with get_session(settings) as session:
        result = build_events_from_documents(
            session,
            day,
            settings=settings,
            lookback_days=lookback,
            max_docs=max_docs,
            run_gpt=not no_gpt,
        )
    console.print(
        f"[green]{BRAND}[/green] build-events {day}: "
        f"clusters={result.clusters} created={result.events_created} "
        f"updated={result.events_updated} evidence+={result.evidence_links}"
    )
    console.print(
        f"  gpt: ok={result.gpt_ok} skipped={result.gpt_skipped} "
        f"not_configured={result.gpt_not_configured} error={result.gpt_error}"
    )
    if result.jev_not_configured:
        console.print("[yellow]JEV_API_KEY not set — events stored with UNKNOWN/null Jev fields[/yellow]")
    if not settings.llm_configured and not no_gpt:
        console.print(
            "[yellow]INDUSRADAR_LLM_API_KEY not set — GPT upgrades soft-skipped[/yellow]"
        )
    for eid in result.event_ids[:10]:
        console.print(f"  - {eid}")


@app.command("generate-daily")
def generate_daily(
    trade_date: str = typer.Option(None, "--date", help="YYYY-MM-DD (historical regenerate OK)"),
    no_llm: bool = typer.Option(False, "--no-llm", help="Deterministic draft only"),
    rebuild_events: bool = typer.Option(
        True,
        "--rebuild-events/--no-rebuild-events",
        help="Rebuild event library from stored docs before report",
    ),
) -> None:
    """Generate / regenerate daily Markdown + DOCX under output/daily/ (no collect)."""
    from indusradar.event_library import build_events_from_documents

    from indusradar.industry_hard import compute_industry_hard

    settings = get_settings()
    day = _parse_day(trade_date)
    init_db(settings)
    with get_session(settings) as session:
        compute_daily_metrics(session, day)
        compute_industry_hard(session, day)
        if rebuild_events:
            try:
                build_events_from_documents(
                    session, day, settings=settings, run_gpt=not no_llm
                )
            except Exception as exc:  # noqa: BLE001
                console.print(f"[yellow]build-events soft-fail:[/yellow] {exc}"[:200])
        report = build_daily_report(session, day, settings=settings, use_llm=not no_llm)
        md, docx = write_daily_artifacts(report, REPO_ROOT / "output" / "daily")
    console.print(f"[green]{BRAND}[/green] daily {report.report_id}")
    console.print(f"  md:   {md}")
    console.print(f"  docx: {docx}")
    if report.missing_fields:
        console.print(f"  missing: {', '.join(report.missing_fields[:12])}")
        if len(report.missing_fields) > 12:
            console.print(f"  … +{len(report.missing_fields) - 12} more")


@app.command("generate-weekly")
def generate_weekly(
    week: str = typer.Option(None, "--week", help="YYYY-Www"),
    no_llm: bool = typer.Option(False, "--no-llm"),
) -> None:
    """Generate weekly Markdown + DOCX from stored daily/events (no market re-collect)."""
    settings = get_settings()
    wid = week or week_id_for(last_weekday())
    init_db(settings)
    with get_session(settings) as session:
        report = build_weekly_report(session, wid, settings=settings, use_llm=not no_llm)
        md, docx = write_weekly_artifacts(report, REPO_ROOT / "output" / "weekly")
    console.print(f"[green]{BRAND}[/green] weekly {report.report_id}")
    console.print(f"  md:   {md}")
    console.print(f"  docx: {docx}")
    theses = report.sections.get("研究假设复核") or {}
    console.print(f"  theses reviewed: {len(theses.get('reviews') or [])}")
    scenarios = report.sections.get("6_三大情景压力测试") or {}
    if scenarios.get("disclaimer"):
        console.print(f"  scenarios: {scenarios['disclaimer']}")


@app.command("run-daily")
def run_daily(
    trade_date: str = typer.Option(None, "--date", help="YYYY-MM-DD"),
    no_llm: bool = typer.Option(False, "--no-llm"),
    no_collect: bool = typer.Option(
        False, "--no-collect", help="Skip collect; regenerate from stored data"
    ),
    no_events: bool = typer.Option(False, "--no-events", help="Skip event-library rebuild"),
) -> None:
    """Full daily pipeline: collect → metrics → build-events → report."""
    from indusradar.progress import rich_progress_printer

    day = _parse_day(trade_date)
    progress = rich_progress_printer(console)
    console.print(f"[bold]{BRAND}[/bold] run-daily [cyan]{day}[/cyan]")
    result = run_daily_pipeline(
        day,
        use_llm=not no_llm,
        collect=not no_collect,
        rebuild_events=not no_events,
        on_progress=progress,
    )
    _print_daily_summary(result)


@app.command("run-weekly")
def run_weekly(
    week: str = typer.Option(None, "--week"),
    no_llm: bool = typer.Option(False, "--no-llm"),
) -> None:
    """Weekly report pipeline."""
    result = run_weekly_pipeline(week, use_llm=not no_llm)
    console.print(result)


@app.command("cron-hint")
def cron_hint() -> None:
    """Print crontab / calendar hints (no LaunchAgents). See docs/SCHEDULE.md."""
    console.print(CRON_HINT)


@app.command("sync-index-defs")
def sync_index_defs() -> None:
    """Upsert config/index_definitions.yaml into SQLite index_definitions."""
    from indusradar.index_registry import sync_index_definitions

    settings = get_settings()
    init_db(settings)
    with get_session(settings) as session:
        result = sync_index_definitions(session, settings=settings)
    console.print(result)


@app.command("jev-list")
def jev_list() -> None:
    """List registered Jev tasks J01–J10 (labels + kind)."""
    from indusradar.jev.registry import list_tasks

    table = Table(title=f"{BRAND} Jev Task Registry")
    table.add_column("Task")
    table.add_column("Kind")
    table.add_column("Version")
    table.add_column("Title")
    table.add_column("Labels")
    for t in list_tasks():
        labels = ",".join(t.labels[:6])
        if len(t.labels) > 6:
            labels += f",…(+{len(t.labels) - 6})"
        if t.score_scale:
            labels = f"score {t.score_scale[0]}–{t.score_scale[1]}"
        table.add_row(t.task_id, t.kind.value, t.version, t.title, labels or "—")
    console.print(table)


@app.command("jev-run")
def jev_run(
    task: str = typer.Option(..., "--task", help="J01..J10 or full task_id"),
    text: str = typer.Option("", "--text", help="Input text (may be empty → UNKNOWN)"),
    input_id: str = typer.Option("cli", "--input-id"),
    raise_missing: bool = typer.Option(False, "--raise-missing"),
) -> None:
    """Run one Jev registry task (soft-fail without JEV_API_KEY)."""
    from indusradar.jev.registry import run_task

    settings = get_settings()
    init_db(settings)
    with get_session(settings) as session:
        result = run_task(
            task,
            input_id=input_id,
            text=text,
            settings=settings,
            raise_if_missing=raise_missing,
            session=session,
        )
    console.print(
        f"[green]{BRAND}[/green] {result.task_id} status={result.validation_status} "
        f"version={result.task_version}"
    )
    if result.error:
        console.print(f"  error: {result.error[:300]}")
    if result.result is not None:
        console.print(f"  result: {result.result}")
    if result.unknown_fields:
        console.print(f"  unknown_fields: {', '.join(result.unknown_fields)}")


@app.command("jev-eval")
def jev_eval(
    show_matrix: bool = typer.Option(
        True,
        "--matrix/--no-matrix",
        help="Print confusion matrices when labeled fixtures exist",
    ),
) -> None:
    """Run offline Jev fixture eval (UNKNOWN smoke + confusion matrix)."""
    from indusradar.jev.eval_runner import run_eval

    report = run_eval()
    console.print(f"[green]{BRAND}[/green] jev-eval fixtures={report['fixture_count']}")
    for tid, row in report["tasks"].items():
        acc = row["accuracy"]
        acc_s = f"{acc:.2%}" if acc is not None else "n/a"
        macro = row.get("macro_f1")
        macro_s = f"{macro:.2%}" if macro is not None else "n/a"
        console.print(
            f"  {tid}: n={row['n']} unknown_rate={row['unknown_rate']:.2%} "
            f"accuracy={acc_s} macro_f1={macro_s} not_configured={row['not_configured']}"
        )
        if show_matrix and row.get("confusion_matrix"):
            cm = row["confusion_matrix"]
            console.print(f"    labels={cm['labels']}")
            for pair, count in sorted((cm.get("pairs") or {}).items()):
                console.print(f"    {pair}: {count}")


@app.command("jev-review-list")
def jev_review_list(
    status: str = typer.Option("pending", "--status", help="pending|reviewed|dismissed|all"),
    limit: int = typer.Option(50, "--limit", min=1, max=500),
) -> None:
    """List human review queue rows (architecture §12.3)."""
    from indusradar.jev.review import list_reviews

    settings = get_settings()
    init_db(settings)
    st = None if status == "all" else status
    with get_session(settings) as session:
        rows = list_reviews(session, status=st, limit=limit)
    table = Table(title=f"{BRAND} Jev review queue ({status})")
    table.add_column("id")
    table.add_column("task")
    table.add_column("input")
    table.add_column("validation")
    table.add_column("status")
    table.add_column("reason")
    for r in rows:
        table.add_row(
            str(r.id),
            r.task_id,
            (r.input_id or "")[:24],
            r.validation_status,
            r.status,
            (r.reason or "")[:60],
        )
    console.print(table)
    console.print(f"rows={len(rows)}")


@app.command("jev-review-resolve")
def jev_review_resolve(
    review_id: int = typer.Option(..., "--id", help="jev_review_queue.id"),
    status: str = typer.Option("reviewed", "--status", help="reviewed|dismissed"),
) -> None:
    """Mark a review-queue row reviewed or dismissed."""
    from indusradar.jev.review import resolve_review

    settings = get_settings()
    init_db(settings)
    with get_session(settings) as session:
        try:
            row = resolve_review(session, review_id, status=status)
        except (KeyError, ValueError) as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc
        console.print(
            f"[green]{BRAND}[/green] review id={row.id} → status={row.status} "
            f"reviewed_at={row.reviewed_at}"
        )


@app.command("configure-jev")
def configure_jev(
    api_key: str = typer.Option(
        None,
        "--api-key",
        help="OpenCode console API key → JEV_API_KEY (omit to open .env / prompt)",
        hide_input=False,
    ),
    base_url: str = typer.Option(None, "--base-url", help="Optional JEV_BASE_URL (SystemOne)"),
    model: str = typer.Option(None, "--model", help="Optional JEV_MODEL (e.g. jev-1.13-free)"),
    open_file: bool = typer.Option(
        True,
        "--open/--no-open",
        help="On Mac/Linux, open .env in the default editor after write",
    ),
    prompt: bool = typer.Option(
        False,
        "--prompt",
        help="Interactively prompt for OpenCode console key → JEV_API_KEY (hidden)",
    ),
) -> None:
    """Write JEV_* keys into local .env (gitignored). Never prints the secret."""
    from getpass import getpass

    from indusradar.jev.env_file import (
        DEFAULT_JEV_BASE_URL,
        ENV_JEV_API_KEY,
        ENV_JEV_BASE_URL,
        ENV_JEV_MODEL,
        open_env_in_editor,
        read_jev_env,
        upsert_env_keys,
    )
    from indusradar.settings import clear_settings_cache

    current = read_jev_env()
    if not current[ENV_JEV_API_KEY]:
        console.print(
            "[yellow]JEV_API_KEY not set.[/yellow] "
            "Paste your OpenCode console API key. "
            "Collect/metrics still work; Jev Choice/Score/Noul soft-fail until configured."
        )

    key = api_key
    if prompt or (key is None and sys.stdin.isatty() and not open_file):
        key = getpass(
            "Paste OpenCode console key as JEV_API_KEY (hidden, empty keeps current): "
        ).strip() or None

    updates: dict[str, str] = {}
    if key is not None:
        updates[ENV_JEV_API_KEY] = key.strip()
    if base_url is not None:
        updates[ENV_JEV_BASE_URL] = base_url.strip() or DEFAULT_JEV_BASE_URL
    if model is not None:
        updates[ENV_JEV_MODEL] = model.strip()

    if updates:
        path = upsert_env_keys(updates)
        clear_settings_cache()
        console.print(f"[green]Updated[/green] {path} keys: {', '.join(updates)}")
        if ENV_JEV_API_KEY in updates:
            console.print("JEV_API_KEY: set" if updates[ENV_JEV_API_KEY] else "JEV_API_KEY: cleared")
    else:
        console.print(
            f"No key changes. Edit `{REPO_ROOT / '.env'}` and set `{ENV_JEV_API_KEY}=...` "
            f"(current: {'set' if current[ENV_JEV_API_KEY] else 'missing'})."
        )

    if open_file:
        ok, msg = open_env_in_editor()
        console.print(msg if ok else f"[red]{msg}[/red]")


@app.command()
def viewer(
    port: int = typer.Option(8501, help="Streamlit port"),
) -> None:
    """Launch the tiny local Streamlit viewer."""
    settings = get_settings()
    if not settings.jev_configured:
        console.print(
            "[yellow]JEV_API_KEY not configured.[/yellow] "
            "Use the viewer Settings expander, or run: indusradar configure-jev"
        )
    app_path = Path(__file__).resolve().parent / "viewer" / "app.py"
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(app_path),
        "--server.address",
        "127.0.0.1",
        "--server.port",
        str(port),
        "--server.headless",
        "true",
    ]
    console.print(f"Starting {BRAND} viewer on http://127.0.0.1:{port}")
    raise typer.Exit(code=subprocess.call(cmd))


def _print_collect(report) -> None:
    table = Table(title=f"{BRAND} collect {report.start} → {report.end}")
    table.add_column("Source")
    table.add_column("OK")
    table.add_column("Count")
    table.add_column("Written+")
    table.add_column("Error")
    for r in report.results:
        table.add_row(
            r.name,
            "yes" if r.ok else "NO",
            str(r.count),
            str(r.written),
            r.error or "",
        )
    console.print(table)


def _print_daily_summary(result: dict) -> None:
    """Compact end-of-run summary (progress lines already streamed)."""
    table = Table(title=f"{BRAND} daily summary", show_header=False)
    table.add_column("k")
    table.add_column("v")
    table.add_row("trade_date", str(result.get("trade_date")))
    table.add_row("report_id", str(result.get("report_id")))
    table.add_row("markdown", str(result.get("markdown")))
    table.add_row("docx", str(result.get("docx")))
    table.add_row("metrics_written", str(result.get("metrics_written")))
    events = result.get("events")
    if isinstance(events, dict):
        table.add_row(
            "events",
            f"created={events.get('created')} updated={events.get('updated')} "
            f"gpt_ok={events.get('gpt_ok')}",
        )
    if result.get("event_error"):
        table.add_row("event_error", str(result["event_error"])[:120])
    collect = result.get("collect") or []
    if collect:
        ok_n = sum(1 for r in collect if r.get("ok"))
        table.add_row("collect", f"{ok_n}/{len(collect)} sources OK")
    console.print(table)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
