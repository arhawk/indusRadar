"""Unified Jev adapter — OpenCode Console SystemOne (Choice / Score / Noul).

POST ``https://opencode.ai/inference/systemone/v1/systemone`` with
``{model, state, questions}``. Response is a flat ``{model, answers, usage?}``
object (no code/data envelope). Auth: Bearer Console API key via ``JEV_API_KEY``
(paid models require it; free ``jev-*-free`` may call keyless). Soft-fail when a
paid model has no key.
Docs: https://opencode.ai/docs/console/api/inference
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import httpx

from indusradar.jev.env_file import (
    DEFAULT_JEV_BASE_URL,
    DEFAULT_JEV_MODEL,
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
                "Copy .env.example → .env and paste your OpenCode console API key into "
                f"{ENV_JEV_API_KEY}, or use `indusradar configure-jev` / Streamlit Settings."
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


# Legacy / prior gateway aliases → OpenCode Console model ids.
_MODEL_ALIASES = {
    "jev-latest": DEFAULT_JEV_MODEL,
    "jev-1.14.0": "jev-1.14",
    "jev-1.13.0": "jev-1.13",
    "typesafe-ai/jev": DEFAULT_JEV_MODEL,
    "typesafe/jev-1.14.0": "jev-1.14",
    "typesafe/jev-1.13.0": "jev-1.13",
    "opencode/jev-1.13-free": DEFAULT_JEV_MODEL,
    "opencode/jev-1.13": "jev-1.13",
    "opencode/jev-1.14": "jev-1.14",
}


def _normalize_model(model: str) -> str:
    raw = (model or "").strip() or DEFAULT_JEV_MODEL
    return _MODEL_ALIASES.get(raw, raw)


def _is_free_model(model: str) -> bool:
    """OpenCode Zen free Jev ids allow keyless SystemOne calls."""
    m = (model or "").strip().lower()
    return m.endswith("-free") or m.endswith("_free")


# SystemOne Score criteria: ordered list, 2–10 levels (API hard max).
SCORE_CRITERIA_MIN = 2
SCORE_CRITERIA_MAX = 10


def _systemone_error_message(payload: dict[str, Any]) -> str:
    """Prefer FastAPI ``detail`` / ``message`` / ``error`` for HTTP error text."""
    detail = payload.get("detail")
    if isinstance(detail, list):
        parts: list[str] = []
        for item in detail[:3]:
            if isinstance(item, dict):
                loc = ".".join(str(x) for x in (item.get("loc") or [])[-3:])
                msg = item.get("msg") or item.get("type") or ""
                parts.append(f"{loc}: {msg}" if loc else str(msg))
            else:
                parts.append(str(item))
        if parts:
            return "; ".join(parts)[:400]
    if isinstance(detail, str) and detail.strip():
        return detail.strip()[:400]
    msg = payload.get("message") or payload.get("error")
    return str(msg)[:400] if msg else ""


def build_score_criteria(
    *,
    scale: tuple[float, float] | None = None,
    levels: list[str] | None = None,
) -> list[str]:
    """Build ≤10 ordered Score level descriptions (SystemOne max).

    OpenCode/SystemOne rejects criteria lists longer than 10 (HTTP 422). A 0–10
    business scale therefore uses 10 levels (indices 0..9), mapped back to
    ``[lo, hi]`` by the adapter.
    """
    if levels:
        cleaned = [str(x).strip() for x in levels if str(x).strip()]
        if len(cleaned) < SCORE_CRITERIA_MIN:
            raise ValueError(
                f"score levels need at least {SCORE_CRITERIA_MIN} descriptions"
            )
        return cleaned[:SCORE_CRITERIA_MAX]

    lo, hi = scale or (0.0, 10.0)
    # Prefer 10 buckets for a 0–10 scale; never exceed API max.
    span = float(hi) - float(lo)
    n_levels = SCORE_CRITERIA_MAX if span >= 9 else max(
        SCORE_CRITERIA_MIN, min(SCORE_CRITERIA_MAX, int(span) + 1)
    )
    top = max(n_levels - 1, 1)
    return [
        f"Level {i}: toward {lo + i * span / top:.1f} on the {lo:g}–{hi:g} scale"
        for i in range(n_levels)
    ]


def map_level_score_to_scale(
    raw_score: float,
    *,
    scale: tuple[float, float],
    n_levels: int,
) -> float:
    """Map SystemOne level-index score (0..n-1, may be fractional) onto ``scale``."""
    lo, hi = scale
    top = max(int(n_levels) - 1, 1)
    mapped = float(lo) + (float(raw_score) / top) * (float(hi) - float(lo))
    # Clamp so schema min/max accept the value (never invent; only bound API noise).
    if mapped < lo:
        return float(lo)
    if mapped > hi:
        return float(hi)
    return mapped


class JevAdapter:
    """Thin client boundary for OpenCode Zen SystemOne Choice / Score / Noul."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.api_key = (self.settings.jev_api_key or "").strip()
        self.base_url = (self.settings.jev_base_url or DEFAULT_JEV_BASE_URL).rstrip("/")
        self.model = _normalize_model(self.settings.jev_model or "")
        if not self.api_key:
            file_env = read_jev_env()
            self.api_key = file_env[ENV_JEV_API_KEY]
            self.base_url = (file_env[ENV_JEV_BASE_URL] or self.base_url).rstrip("/")
            self.model = _normalize_model(file_env[ENV_JEV_MODEL] or self.model)

    @property
    def configured(self) -> bool:
        # Free OpenCode Jev models accept keyless SystemOne; paid ids still need a key.
        return bool(self.api_key) or _is_free_model(self.model)

    def systemone_url(self) -> str:
        """Resolve SystemOne POST endpoint from configured base URL."""
        base = self.base_url.rstrip("/")
        if base.endswith("/systemone"):
            return base
        # Allow API-root style bases: .../v1 or .../zen/v1
        return f"{base}/systemone"

    # Back-compat name used by older tests / callers.
    def decisions_url(self) -> str:
        return self.systemone_url()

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
        """POST SystemOne; return the flat response body when ``answers`` is present."""
        url = self.systemone_url()
        body: dict[str, Any] = {
            "state": state or "",
            "questions": {question_id: question},
        }
        if self.model:
            body["model"] = self.model

        # Prefer Bearer when set. Free models also allow keyless; if a leftover non-OpenCode
        # key yields 401, retry once without Authorization (migration from jevai.org keys).
        auth_modes: list[str | None] = []
        if self.api_key:
            auth_modes.append("bearer")
            if _is_free_model(self.model):
                auth_modes.append(None)
        else:
            auth_modes.append(None)

        last_err: Exception | None = None
        with httpx.Client(timeout=timeout) as client:
            for auth_mode in auth_modes:
                headers = {"Content-Type": "application/json"}
                if auth_mode == "bearer" and self.api_key:
                    headers["Authorization"] = f"Bearer {self.api_key}"
                attempts = 3
                for attempt in range(1, attempts + 1):
                    resp = client.post(url, headers=headers, json=body)
                    try:
                        payload = resp.json()
                    except Exception:
                        if resp.status_code in {502, 503, 504} and attempt < attempts:
                            last_err = RuntimeError(
                                f"jev systemone HTTP {resp.status_code} (non-JSON gateway body)"
                            )
                            continue
                        raise RuntimeError(
                            f"jev systemone HTTP {resp.status_code} (non-JSON body)"
                        ) from None
                    if not isinstance(payload, dict):
                        raise RuntimeError(
                            f"jev systemone response not an object: {type(payload).__name__}"
                        )
                    # Legacy jevai.org envelope (code/data) — surface clearly if misconfigured.
                    if "code" in payload and "data" in payload:
                        code = payload.get("code")
                        if code is not None and code != 0:
                            msg = payload.get("message") or "unknown error"
                            raise RuntimeError(f"jev systemone legacy code={code}: {msg}")
                        data = payload.get("data")
                        if isinstance(data, dict) and "answers" in data:
                            payload = data
                    if resp.status_code == 401 and auth_mode == "bearer" and None in auth_modes:
                        # Fall through to keyless free-tier attempt.
                        last_err = RuntimeError(
                            "jev systemone HTTP 401 with Bearer; retrying keyless free model"
                        )
                        break
                    if resp.is_error:
                        if resp.status_code in {502, 503, 504} and attempt < attempts:
                            msg = _systemone_error_message(payload)
                            last_err = RuntimeError(
                                f"jev systemone HTTP {resp.status_code}"
                                + (f": {msg}" if msg else "")
                            )
                            continue
                        msg = _systemone_error_message(payload)
                        raise RuntimeError(
                            f"jev systemone HTTP {resp.status_code}"
                            + (f": {msg}" if msg else "")
                        )
                    if "answers" not in payload or not isinstance(payload.get("answers"), dict):
                        raise RuntimeError("jev systemone response missing answers object")
                    return payload
                else:
                    continue
                # 401 → next auth mode
                continue
        if last_err is not None:
            raise last_err
        raise RuntimeError("jev systemone failed with no response")

    # Older name kept for monkeypatch compatibility in tests.
    def _post_decisions(self, **kwargs: Any) -> dict[str, Any]:
        return self._post_systemone(**kwargs)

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
                raw={
                    "model": data.get("model"),
                    "usage": data.get("usage"),
                    "answer": answer,
                },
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
        try:
            criteria = build_score_criteria(scale=(lo, hi), levels=levels)
        except ValueError as exc:
            return self._http_error(
                task_id=task_id,
                task_kind=JevTaskKind.SCORE,
                input_id=input_id,
                task_version=task_version,
                error=str(exc),
            )
        qid = "q"
        try:
            data = self._post_systemone(
                state=text or "",
                question_id=qid,
                question={
                    "type": "score",
                    "instructions": instructions
                    or f"Rate the content on a {lo:g}–{hi:g} importance/risk scale for task {task_id}. "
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
            try:
                raw_f = float(raw_score)
            except (TypeError, ValueError):
                return self._http_error(
                    task_id=task_id,
                    task_kind=JevTaskKind.SCORE,
                    input_id=input_id,
                    task_version=task_version,
                    error=f"systemone score not numeric: {type(raw_score).__name__}",
                    raw={"response": data},
                )
            mapped = map_level_score_to_scale(
                raw_f, scale=(float(lo), float(hi)), n_levels=len(criteria)
            )
            return JevCallResult(
                task_id=task_id,
                task_kind=JevTaskKind.SCORE,
                task_version=task_version,
                input_id=input_id,
                result={
                    "score": round(mapped, 4),
                    "raw_level_score": raw_score,
                    "n_levels": len(criteria),
                    "probabilities": answer.get("probabilities") or {},
                    "legend": answer.get("legend"),
                },
                confidence=float(confidence) if confidence is not None else None,
                validation_status="ok",
                raw={
                    "model": data.get("model"),
                    "usage": data.get("usage"),
                    "answer": answer,
                },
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
                raw={
                    "model": data.get("model"),
                    "usage": data.get("usage"),
                    "answer": answer,
                },
            )
        except Exception as exc:  # noqa: BLE001
            return self._http_error(
                task_id=task_id,
                task_kind=JevTaskKind.NOUL,
                input_id=input_id,
                task_version=task_version,
                error=f"systemone noul failed: {exc}",
            )
