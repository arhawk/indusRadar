"""Runtime settings from environment (DeepSeek pattern mirrors GNI, INDUSRADAR_ prefix)."""

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="INDUSRADAR_",
        extra="ignore",
    )

    env: str = "dev"
    log_level: str = "INFO"
    timezone: str = "Asia/Shanghai"
    database_url: str = "sqlite+pysqlite:///./data/indusradar.db"

    llm_provider: str = "deepseek"
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-chat"

    fred_api_key: str = ""
    market_data_api_key: str = ""
    news_api_key: str = ""

    # Jev uses unprefixed JEV_* names (Zhao bootstrap ask). AliasChoices bypasses
    # INDUSRADAR_ prefix for these fields; INDUSRADAR_JEV_* also accepted.
    jev_api_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "JEV_API_KEY",
            "INDUSRADAR_JEV_API_KEY",
            "OPENCODE_API_KEY",
        ),
    )
    jev_base_url: str = Field(
        default="https://opencode.ai/inference/systemone/v1/systemone",
        validation_alias=AliasChoices("JEV_BASE_URL", "INDUSRADAR_JEV_BASE_URL"),
    )
    jev_model: str = Field(
        default="jev-1.13-free",
        validation_alias=AliasChoices("JEV_MODEL", "INDUSRADAR_JEV_MODEL"),
    )

    watchlist_path: str = str(REPO_ROOT / "config" / "watchlist.yaml")
    sources_path: str = str(REPO_ROOT / "config" / "sources.example.yaml")
    index_definitions_path: str = str(REPO_ROOT / "config" / "index_definitions.yaml")
    optical_metrics_path: str = str(REPO_ROOT / "config" / "optical_metrics.yaml")
    research_coverage_path: str = str(REPO_ROOT / "config" / "research_coverage.yaml")

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key.strip())

    @property
    def jev_configured(self) -> bool:
        return bool(self.jev_api_key.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()


def clear_settings_cache() -> None:
    """Drop cached settings after local ``.env`` edits (viewer / configure-jev)."""
    get_settings.cache_clear()
