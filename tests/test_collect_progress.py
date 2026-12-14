"""Collect / daily pipeline emit live progress callbacks."""

from __future__ import annotations

from datetime import date

from indusradar.collectors.pipeline import run_collect
from indusradar.progress import rich_progress_printer


def test_mock_collect_emits_start_and_done() -> None:
    events: list[tuple[str, str]] = []

    def on_progress(event: str, name: str, /, **detail) -> None:
        events.append((event, name))

    day = date(2026, 12, 1)
    report = run_collect(
        day,
        day,
        use_mock=True,
        on_progress=on_progress,
    )
    assert report.ok
    assert ("collect_start", "mock_market") in events
    assert ("collect_done", "mock_market") in events
    assert ("collect_start", "mock_news") in events
    assert ("collect_done", "mock_news") in events
    # start before done for each source
    starts = [i for i, e in enumerate(events) if e[0] == "collect_start"]
    dones = [i for i, e in enumerate(events) if e[0] == "collect_done"]
    assert starts and dones and starts[0] < dones[0]


def test_rich_progress_printer_smoke() -> None:
    printer = rich_progress_printer()
    printer("stage", "collect", detail="2026-12-01 → 2026-12-01")
    printer("collect_start", "mock_market", index=1)
    printer("collect_done", "mock_market", index=1, ok=True, count=3, written=3)
    printer("collect_done", "bad_src", index=2, ok=False, count=0, written=0, error="boom")
    printer("stage", "done", detail="ok")
