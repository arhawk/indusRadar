"""Minimal DeepSeek JSON client — env pattern mirrors GNI (INDUSRADAR_LLM_*)."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from indusradar.settings import Settings, get_settings


@dataclass
class LLMCallResult:
    parsed: dict[str, Any]
    raw_text: str
    provider: str
    model_version: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int


def _extract_json(text: str) -> dict[str, Any] | None:
    text = text.strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


class DeepSeekClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if not self.settings.llm_api_key:
            raise RuntimeError("INDUSRADAR_LLM_API_KEY not configured")

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
        max_tokens: int = 4000,
        timeout: float = 90.0,
        max_retries: int = 1,
    ) -> LLMCallResult:
        url = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.settings.llm_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        last_err: Exception | None = None
        for attempt in range(max_retries + 1):
            t0 = time.monotonic()
            try:
                with httpx.Client(timeout=timeout) as client:
                    resp = client.post(url, headers=headers, json=body)
                    if resp.status_code in {429, 500, 502, 503, 504} and attempt < max_retries:
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                raw = str(data["choices"][0]["message"]["content"] or "")
                parsed = _extract_json(raw)
                if parsed is None:
                    raise ValueError("LLM response was not a JSON object")
                usage = data.get("usage") or {}
                return LLMCallResult(
                    parsed=parsed,
                    raw_text=raw,
                    provider="deepseek",
                    model_version=str(data.get("model") or self.settings.llm_model),
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    completion_tokens=int(usage.get("completion_tokens") or 0),
                    latency_ms=int((time.monotonic() - t0) * 1000),
                )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt >= max_retries:
                    break
                time.sleep(1.0)
        raise RuntimeError(f"DeepSeek call failed: {last_err}")
