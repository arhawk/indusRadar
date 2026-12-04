"""Unified Jev adapter — Choice / Score / Noul placeholders (soft-fail).

Real HTTP shapes depend on the installed Jev product version (see architecture
master §3.1). This stub validates configuration and returns structured errors
without crashing collect / metrics pipelines.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from indusradar.jev.env_file import (
    DEFAULT_JEV_BASE_URL,
    ENV_JEV_API_KEY,
    ENV_JEV_BASE_URL,
    ENV_JEV_MODEL,
    read_jev_env,
)
from indusradar.settings import Settings, get_settings


class JevTaskKind(str, Enum):
    CHOICE = "choice"
    SCORE = "score"
    NOUL = "noul"


class JevNotConfiguredError(RuntimeError):
    """Raised when ``JEV_API_KEY`` is missing — soft for pipelines, hard for explicit calls."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            message
            or (
                f"{ENV_JEV_API_KEY} not configured. "
                "Copy .env.example → .env and set the key, or use "
                "`indusradar configure-jev` / the Streamlit Settings expander."
            )
        )


@dataclass
class JevCallResult:
    """Unified result envelope (architecture master §11)."""

    task_id: str
    task_kind: JevTaskKind
    task_version: str
    input_id: str
    result: Any | None
    confidence: float | None = None
    unknown_fields: list[str] = field(default_factory=list)
    validation_status: str = "ok"  # ok | unknown | error | not_configured
    error: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.validation_status == "ok" and self.error is None


class JevAdapter:
    """Thin client boundary for Jev Choice / Score / Noul.

    Missing API key → soft ``JevCallResult`` with ``validation_status=not_configured``
    when ``raise_if_missing=False`` (default for pipeline use). Explicit CLI/tests
    can set ``raise_if_missing=True``.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        # Prefer Settings (loads .env) then direct file/env fallback.
        self.api_key = (self.settings.jev_api_key or "").strip()
        self.base_url = (self.settings.jev_base_url or DEFAULT_JEV_BASE_URL).rstrip("/")
        self.model = (self.settings.jev_model or "").strip()
        if not self.api_key:
            file_env = read_jev_env()
            self.api_key = file_env[ENV_JEV_API_KEY]
            self.base_url = (file_env[ENV_JEV_BASE_URL] or self.base_url).rstrip("/")
            self.model = file_env[ENV_JEV_MODEL] or self.model

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _missing(self, *, task_id: str, task_kind: JevTaskKind, input_id: str) -> JevCallResult:
        return JevCallResult(
            task_id=task_id,
            task_kind=task_kind,
            task_version="0.0.0-stub",
            input_id=input_id,
            result=None,
            confidence=None,
            unknown_fields=["result"],
            validation_status="not_configured",
            error=str(JevNotConfiguredError()),
        )

    def _not_implemented(
        self,
        *,
        task_id: str,
        task_kind: JevTaskKind,
        input_id: str,
    ) -> JevCallResult:
        return JevCallResult(
            task_id=task_id,
            task_kind=task_kind,
            task_version="0.0.0-stub",
            input_id=input_id,
            result=None,
            confidence=None,
            unknown_fields=["result"],
            validation_status="error",
            error=(
                "JevAdapter stub: HTTP Choice/Score/Noul not wired yet. "
                f"Configured base_url={self.base_url!r} model={self.model or '(unset)'}. "
                "Confirm real Jev install URL/model, then implement Phase 3 J01–J10."
            ),
            raw={"base_url": self.base_url, "model": self.model or None},
        )

    def choice(
        self,
        *,
        task_id: str,
        input_id: str,
        text: str,
        labels: list[str],
        task_version: str = "0.0.0-stub",
        raise_if_missing: bool = False,
        **_: Any,
    ) -> JevCallResult:
        """Multi-class classification (master §5 Choice tasks)."""
        _ = (text, labels, task_version)  # reserved for real client
        if not self.configured:
            if raise_if_missing:
                raise JevNotConfiguredError()
            return self._missing(task_id=task_id, task_kind=JevTaskKind.CHOICE, input_id=input_id)
        return self._not_implemented(
            task_id=task_id, task_kind=JevTaskKind.CHOICE, input_id=input_id
        )

    def score(
        self,
        *,
        task_id: str,
        input_id: str,
        text: str,
        scale: tuple[float, float] | None = None,
        task_version: str = "0.0.0-stub",
        raise_if_missing: bool = False,
        **_: Any,
    ) -> JevCallResult:
        """Grade / numeric score judgment (master §5 Score tasks)."""
        _ = (text, scale, task_version)
        if not self.configured:
            if raise_if_missing:
                raise JevNotConfiguredError()
            return self._missing(task_id=task_id, task_kind=JevTaskKind.SCORE, input_id=input_id)
        return self._not_implemented(
            task_id=task_id, task_kind=JevTaskKind.SCORE, input_id=input_id
        )

    def noul(
        self,
        *,
        task_id: str,
        input_id: str,
        text: str,
        task_version: str = "0.0.0-stub",
        raise_if_missing: bool = False,
        **_: Any,
    ) -> JevCallResult:
        """Binary / ternary evidence judgment (master §5 Noul — e.g. J09)."""
        _ = (text, task_version)
        if not self.configured:
            if raise_if_missing:
                raise JevNotConfiguredError()
            return self._missing(task_id=task_id, task_kind=JevTaskKind.NOUL, input_id=input_id)
        return self._not_implemented(
            task_id=task_id, task_kind=JevTaskKind.NOUL, input_id=input_id
        )
