"""Unified document-collector protocol (Phase 2) — separate adapters implement this."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

from indusradar.collectors.health import SourceHealth
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import NewsDocument

DOC_TYPE_NEWS = "news"
DOC_TYPE_ANNOUNCEMENT = "announcement"
DOC_TYPE_POLICY = "policy"
DOC_TYPE_TENDER = "tender"


class DocumentAdapter(ABC):
    """One adapter per source family — not a mega collect function."""

    source_id: str
    document_type: str

    @abstractmethod
    def collect_documents(
        self, start: date, end: date, config: WatchlistConfig
    ) -> tuple[list[NewsDocument], list[SourceHealth]]:
        raise NotImplementedError
