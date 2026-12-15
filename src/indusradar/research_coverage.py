"""Load research_coverage.yaml (daily §7 denominators + risk transmission paths)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from indusradar.settings import REPO_ROOT, get_settings


class IndustrySlotExpect(BaseModel):
    id: str
    label: str


class TransmissionPath(BaseModel):
    path: str
    default_class: str = "RESEARCH_INFERENCE"


class MonitoringMetric(BaseModel):
    id: str
    name: str
    verification_metric: str = ""


class ResearchCoverageConfig(BaseModel):
    entities_expected_from: str = "watchlist_enabled"
    industry_hard_slots: list[IndustrySlotExpect] = Field(default_factory=list)
    expected_source_prefixes: list[str] = Field(default_factory=list)
    risk_transmission_paths: dict[str, list[TransmissionPath]] = Field(default_factory=dict)
    monitoring_metrics: list[MonitoringMetric] = Field(default_factory=list)


def load_research_coverage(path: str | Path | None = None) -> ResearchCoverageConfig:
    cfg_path = Path(path or get_settings().research_coverage_path)
    if not cfg_path.is_file():
        cfg_path = REPO_ROOT / "config" / "research_coverage.yaml"
    if not cfg_path.is_file():
        return ResearchCoverageConfig()
    raw: dict[str, Any] = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    # Coerce transmission path lists
    paths = raw.get("risk_transmission_paths") or {}
    if isinstance(paths, dict):
        coerced: dict[str, list[dict[str, Any]]] = {}
        for k, v in paths.items():
            if isinstance(v, list):
                coerced[k] = [x if isinstance(x, dict) else {"path": str(x)} for x in v]
            else:
                coerced[k] = []
        raw["risk_transmission_paths"] = coerced
    return ResearchCoverageConfig.model_validate(raw)


@lru_cache
def cached_research_coverage() -> ResearchCoverageConfig:
    return load_research_coverage()
