"""Unified Jev adapter — TypeSafe System One HTTP (Choice / Score / Noul).

POST ``{base}/v1/systemone`` with ``{state, model, questions}``.
Missing API key → soft ``not_configured`` (collect/metrics unaffected).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import httpx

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
    """Thin client boundary for TypeSafe/Jev Choice / Score / Noul."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.api_key = (self.settings.jev_api_key or "").strip()
        self.base_url = (self.settings.jev_base_url or DEFAULT_JEV_BASE_URL).rstrip("/")
        self.model = (self.settings.jev_model or "jev-latest").strip() or "jev-latest"
        if not self.api_key:
            file_env = read_jev_env()
            self.api_key = file_env[ENV_JEV_API_KEY]
            self.base_url = (file_env[ENV_JEV_BASE_URL] or self.base_url).rstrip("/")
            self.model = file_env[ENV_JEV_MODEL] or self.model

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def systemone_url(self) -> str:
        """Resolve TypeSafe System One endpoint from configured base URL."""
        base = self.base_url.rstrip("/")
        if base.endswith("/systemone"):
            return base
        if base.endswith("/v1"):
            return f"{base}/systemone"
        # api.typesafe.ai or api.jev.ai → /v1/systemone
        return f"{base}/v1/systemone"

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

    def _http_error(
        self,
        *,
        task_id: str,
        task_kind: JevTaskKind,
        input_id: str,
        task_version: str,
        error: str,
        raw: dict[str, Any] | None = None,
    ) -> JevCallResult:
        return JevCallResult(
            task_id=task_id,
            task_kind=task_kind,
            task_version=task_version,
            input_id=input_id,
            result=None,
            confidence=None,
            unknown_fields=["result"],
            validation_status="error",
            error=error[:500],
            raw={"base_url": self.base_url, "model": self.model, **(raw or {})},
        )

    def _post_systemone(
        self,
        *,
        state: str,
        question_id: str,
        question: dict[str, Any],
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        url = self.systemone_url()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "state": state,
            "model": self.model or "jev-latest",
            "questions": {question_id: question},
        }
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            return resp.json()

    def choice(
        self,
        *,
        task_id: str,
        input_id: str,
        text: str,
        labels: list[str],
        task_version: str = "1.0",
        raise_if_missing: bool = False,
        instructions: str | None = None,
        **_: Any,
    ) -> JevCallResult:
        """Multi-class classification (master §5 Choice tasks)."""
        if not self.configured:
            if raise_if_missing:
                raise JevNotConfiguredError()
            return self._missing(task_id=task_id, task_kind=JevTaskKind.CHOICE, input_id=input_id)
        if not labels:
            return self._http_error(
                task_id=task_id,
                task_kind=JevTaskKind.CHOICE,
                input_id=input_id,
                task_version=task_version,
                error="choice requires non-empty labels",
            )
        criteria = {lab: f"Select when the content best matches: {lab}" for lab in labels}
        qid = "q"
        try:
            data = self._post_systemone(
                state=text or "",
                question_id=qid,
                question={
                    "type": "choice",
                    "instructions": instructions
                    or f"Classify the content into exactly one of the provided options for task {task_id}.",
                    "criteria": criteria,
                },
            )
            answer = (data.get("answers") or {}).get(qid) or {}
            choice = answer.get("choice")
            confidence = answer.get("confidence")
            if choice is None:
                return self._http_error(
                    task_id=task_id,
                    task_kind=JevTaskKind.CHOICE,
                    input_id=input_id,
                    task_version=task_version,
                    error="systemone response missing choice",
                    raw={"response": data},
                )
            return JevCallResult(
                task_id=task_id,
                task_kind=JevTaskKind.CHOICE,
                task_version=task_version,
                input_id=input_id,
                result={
                    "label": choice,
                    "probabilities": answer.get("probabilities") or {},
                },
                confidence=float(confidence) if confidence is not None else None,
                validation_status="ok",
                raw={"model": data.get("model"), "usage": data.get("usage"), "answer": answer},
            )
        except Exception as exc:  # noqa: BLE001 — soft-fail HTTP
            return self._http_error(
                task_id=task_id,
                task_kind=JevTaskKind.CHOICE,
                input_id=input_id,
                task_version=task_version,
                error=f"systemone choice failed: {exc}",
            )

    def score(
        self,
        *,
        task_id: str,
        input_id: str,
        text: str,
        scale: tuple[float, float] | None = None,
        task_version: str = "1.0",
        raise_if_missing: bool = False,
        instructions: str | None = None,
        levels: list[str] | None = None,
        **_: Any,
    ) -> JevCallResult:
        """Grade / numeric score judgment (master §5 Score tasks)."""
        if not self.configured:
            if raise_if_missing:
                raise JevNotConfiguredError()
            return self._missing(task_id=task_id, task_kind=JevTaskKind.SCORE, input_id=input_id)
        lo, hi = scale or (0.0, 10.0)
        # TypeSafe Score uses ordered level descriptions (0..n-1). Map 0–10 → 11 levels.
        n_levels = max(2, min(11, int(hi - lo) + 1))
        criteria = levels or [
            f"Level {i}: toward {lo + i * (hi - lo) / max(n_levels - 1, 1):.1f} on the scale"
            for i in range(n_levels)
        ]
        qid = "q"
        try:
            data = self._post_systemone(
                state=text or "",
                question_id=qid,
                question={
                    "type": "score",
                    "instructions": instructions
                    or f"Rate the content on a {lo}–{hi} importance/risk scale for task {task_id}. "
                    "If evidence is insufficient, prefer the lowest-confidence middle-avoiding "
                    "interpretation; do not invent facts.",
                    "criteria": criteria,
                },
            )
            answer = (data.get("answers") or {}).get(qid) or {}
            raw_score = answer.get("score")
            confidence = answer.get("confidence")
            if raw_score is None:
                return self._http_error(
                    task_id=task_id,
                    task_kind=JevTaskKind.SCORE,
                    input_id=input_id,
                    task_version=task_version,
                    error="systemone response missing score",
                    raw={"response": data},
                )
            # Map level index spectrum → [lo, hi]
            top = max(len(criteria) - 1, 1)
            mapped = float(lo) + (float(raw_score) / top) * (float(hi) - float(lo))
            return JevCallResult(
                task_id=task_id,
                task_kind=JevTaskKind.SCORE,
                task_version=task_version,
                input_id=input_id,
                result={
                    "score": round(mapped, 4),
                    "raw_level_score": raw_score,
                    "probabilities": answer.get("probabilities") or {},
                    "legend": answer.get("legend"),
                },
                confidence=float(confidence) if confidence is not None else None,
                validation_status="ok",
                raw={"model": data.get("model"), "usage": data.get("usage"), "answer": answer},
            )
        except Exception as exc:  # noqa: BLE001
            return self._http_error(
                task_id=task_id,
                task_kind=JevTaskKind.SCORE,
                input_id=input_id,
                task_version=task_version,
                error=f"systemone score failed: {exc}",
            )

    def noul(
        self,
        *,
        task_id: str,
        input_id: str,
        text: str,
        task_version: str = "1.0",
        raise_if_missing: bool = False,
        instructions: str | None = None,
        **_: Any,
    ) -> JevCallResult:
        """Binary / ternary evidence judgment (YES/NO/UNKNOWN via probability bands)."""
        if not self.configured:
            if raise_if_missing:
                raise JevNotConfiguredError()
            return self._missing(task_id=task_id, task_kind=JevTaskKind.NOUL, input_id=input_id)
        qid = "q"
        try:
            data = self._post_systemone(
                state=text or "",
                question_id=qid,
                question={
                    "type": "noul",
                    "instructions": instructions
                    or f"Is there clear direct evidence for the claim in task {task_id}? "
                    "Answer yes only with explicit supporting text; otherwise no.",
                    "criteria": {
                        "true": "Clear direct evidence is present in the provided text",
                        "false": "No clear direct evidence in the provided text",
                    },
                },
            )
            answer = (data.get("answers") or {}).get(qid) or {}
            p = answer.get("noul")
            if p is None:
                return self._http_error(
                    task_id=task_id,
                    task_kind=JevTaskKind.NOUL,
                    input_id=input_id,
                    task_version=task_version,
                    error="systemone response missing noul",
                    raw={"response": data},
                )
            pf = float(p)
            # Mid band → UNKNOWN (missing evidence ≠ NO).
            if pf >= 0.66:
                label = "YES"
            elif pf <= 0.33:
                label = "NO"
            else:
                label = "UNKNOWN"
            return JevCallResult(
                task_id=task_id,
                task_kind=JevTaskKind.NOUL,
                task_version=task_version,
                input_id=input_id,
                result={"answer": label, "noul": pf},
                confidence=abs(pf - 0.5) * 2.0,
                validation_status="ok",
                unknown_fields=["answer"] if label == "UNKNOWN" else [],
                raw={"model": data.get("model"), "usage": data.get("usage"), "answer": answer},
            )
        except Exception as exc:  # noqa: BLE001
            return self._http_error(
                task_id=task_id,
                task_kind=JevTaskKind.NOUL,
                input_id=input_id,
                task_version=task_version,
                error=f"systemone noul failed: {exc}",
            )
