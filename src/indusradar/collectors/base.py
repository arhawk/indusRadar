"""Collector interface — Phase 0."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from typing import Generic, TypeVar

from indusradar.config_loader import WatchlistConfig

T = TypeVar("T")


class Collector(ABC, Generic[T]):
    source_id: str

    @abstractmethod
    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[T]:
        raise NotImplementedError
