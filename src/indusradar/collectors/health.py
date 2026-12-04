"""Per-source collect health records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class SourceHealth:
    source_id: str
    ok: bool
    item_count: int = 0
    http_status: int | None = None
    error: str | None = None
    latest_published_at: datetime | None = None
    checked_at: datetime | None = None
