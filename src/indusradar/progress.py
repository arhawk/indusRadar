"""Lightweight pipeline progress callbacks (TTY-friendly; quiet when None)."""

from __future__ import annotations

from typing import Any, Literal, Protocol

ProgressEvent = Literal[
    "stage",
    "collect_start",
    "collect_done",
]


class ProgressFn(Protocol):
    def __call__(
        self,
        event: ProgressEvent,
        name: str,
        /,
        **detail: Any,
    ) -> None: ...


def noop_progress(event: ProgressEvent, name: str, /, **detail: Any) -> None:
    return None


def rich_progress_printer(console: Any | None = None) -> ProgressFn:
    """Human-readable Chinese progress for CLI / ``make daily``."""
    from rich.console import Console

    c = console or Console(stderr=False)

    def _print(event: ProgressEvent, name: str, /, **detail: Any) -> None:
        if event == "stage":
            label = {
                "collect": "① 数据采集",
                "metrics": "② 指标计算",
                "events": "③ 事件库",
                "report": "④ 生成日报",
                "done": "完成",
            }.get(name, name)
            extra = detail.get("detail") or ""
            if name == "done":
                c.print(f"[bold green]✓ {label}[/bold green] {extra}".rstrip())
            else:
                c.print(f"[bold cyan]▸ {label}[/bold cyan] {extra}".rstrip())
            return

        idx = detail.get("index")
        prefix = f"[dim]{idx}.[/dim] " if idx is not None else ""

        if event == "collect_start":
            c.print(f"  {prefix}[white]{name}[/white] …")
            return

        if event == "collect_done":
            ok = bool(detail.get("ok"))
            count = detail.get("count", 0)
            written = detail.get("written", 0)
            err = detail.get("error")
            if ok:
                c.print(
                    f"  {prefix}[green]✓[/green] {name}  "
                    f"[dim]{count} 条 / 写入 +{written}[/dim]"
                )
            else:
                msg = (err or "failed")[:120]
                c.print(f"  {prefix}[red]✗[/red] {name}  [dim]{msg}[/dim]")

    return _print
