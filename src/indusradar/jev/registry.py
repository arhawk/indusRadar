"""Jev Task Registry — lookup and run J01–J10 with schema + UNKNOWN handling."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from indusradar.jev.adapter import JevAdapter, JevCallResult, JevNotConfiguredError, JevTaskKind
from indusradar.jev.logging_store import log_jev_call
from indusradar.jev.map_results import map_adapter_result
from indusradar.jev.review import maybe_enqueue_review
from indusradar.jev.tasks import JevTaskDefinition, JevTaskId, build_task_catalog
from indusradar.jev.unknown import unknown_result_payload
from indusradar.jev.validate import validate_task_envelope
from indusradar.settings import Settings, get_settings

_CATALOG: dict[str, JevTaskDefinition] | None = None


def get_catalog() -> dict[str, JevTaskDefinition]:
    global _CATALOG
    if _CATALOG is None:
        _CATALOG = build_task_catalog()
    return _CATALOG


def list_tasks() -> list[JevTaskDefinition]:
    return list(get_catalog().values())


def get_task(task_id: str) -> JevTaskDefinition:
    catalog = get_catalog()
    # Allow short aliases J01..J10
    if task_id in catalog:
        return catalog[task_id]
    alias = {
        "J01": JevTaskId.J01.value,
        "J02": JevTaskId.J02.value,
        "J03": JevTaskId.J03.value,
        "J04": JevTaskId.J04.value,
        "J05": JevTaskId.J05.value,
        "J06": JevTaskId.J06.value,
        "J07": JevTaskId.J07.value,
        "J08": JevTaskId.J08.value,
        "J09": JevTaskId.J09.value,
        "J10": JevTaskId.J10.value,
    }.get(task_id.upper())
    if alias and alias in catalog:
        return catalog[alias]
    raise KeyError(f"Unknown Jev task_id: {task_id}")


def input_hash(text: str, extra: dict[str, Any] | None = None) -> str:
    payload = text.strip() + "\n" + repr(sorted((extra or {}).items()))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def run_task(
    task_id: str,
    *,
    input_id: str,
    text: str,
    adapter: JevAdapter | None = None,
    settings: Settings | None = None,
    raise_if_missing: bool = False,
    document_id: str | None = None,
    event_id: str | None = None,
    session: Any | None = None,
    extra: dict[str, Any] | None = None,
) -> JevCallResult:
    """Run one registered task. Soft-fails without JEV_API_KEY; never invents numbers."""
    settings = settings or get_settings()
    adapter = adapter or JevAdapter(settings)
    task = get_task(task_id)
    ih = input_hash(text, extra)

    if not adapter.configured:
        if raise_if_missing:
            raise JevNotConfiguredError()
        result = adapter._missing(  # noqa: SLF001 — shared soft-fail envelope
            task_id=task.task_id, task_kind=task.kind, input_id=input_id
        )
        result.task_version = task.version
        result.raw = {**(result.raw or {}), "input_hash": ih, "model": adapter.model or None}
        _persist(session, result, document_id=document_id, event_id=event_id, model=adapter.model)
        return result

    # Prefer real HTTP when wired; otherwise return schema-valid UNKNOWN (no invented labels).
    remote = _dispatch(adapter, task, input_id=input_id, text=text, raise_if_missing=False)
    if remote.validation_status == "ok" and remote.result is not None:
        mapped = map_adapter_result(task, remote, text=text, extra=extra)
        envelope = {
            "task_id": task.task_id,
            "task_version": task.version,
            "input_id": input_id,
            "result": mapped["result"],
            "confidence": mapped.get("confidence"),
            "unknown_fields": mapped.get("unknown_fields") or [],
            "validation_status": "ok",
        }
        ok, errors = validate_task_envelope(task.schema_name, envelope)
        if ok:
            remote.validation_status = "ok"
            remote.result = envelope["result"]
            remote.confidence = envelope.get("confidence")
            remote.unknown_fields = list(envelope.get("unknown_fields") or [])
            remote.task_version = task.version
            remote.raw = {**(remote.raw or {}), "input_hash": ih, "model": adapter.model or None}
            _persist(session, remote, document_id=document_id, event_id=event_id, model=adapter.model)
            maybe_enqueue_review(session, remote, task)
            return remote
        # Schema reject after a remote ok → soft UNKNOWN payload (never wipe to None
        # when a schema-valid UNKNOWN envelope can still be persisted).
        remote.raw = {
            **(remote.raw or {}),
            "input_hash": ih,
            "model": adapter.model or None,
            "schema_errors": errors,
            "rejected_result": envelope.get("result"),
        }
        remote.error = "schema_validation_failed: " + "; ".join(errors)[:400]
        # Fall through to UNKNOWN envelope below.
        remote.validation_status = "error"

    # HTTP error / unavailable → UNKNOWN payload that passes schema (never invent labels).
    unknown_payload = unknown_result_payload(task, text=text, extra=extra)
    envelope = {
        "task_id": task.task_id,
        "task_version": task.version,
        "input_id": input_id,
        "result": unknown_payload["result"],
        "confidence": unknown_payload.get("confidence"),
        "unknown_fields": unknown_payload.get("unknown_fields") or [],
        "validation_status": "unknown",
    }
    ok, errors = validate_task_envelope(task.schema_name, envelope)
    result = JevCallResult(
        task_id=task.task_id,
        task_kind=task.kind,
        task_version=task.version,
        input_id=input_id,
        result=envelope["result"] if ok else None,
        confidence=envelope.get("confidence"),
        unknown_fields=list(envelope.get("unknown_fields") or []),
        validation_status="unknown" if ok else "error",
        error=None
        if ok
        else (
            (remote.error or "jev_unavailable")
            + "; schema_errors="
            + "; ".join(errors)[:200]
        ),
        raw={
            "input_hash": ih,
            "model": adapter.model or None,
            "base_url": adapter.base_url,
            "remote_status": remote.validation_status,
            "remote_error": remote.error,
            "schema_errors": (remote.raw or {}).get("schema_errors"),
            "rejected_result": (remote.raw or {}).get("rejected_result"),
        },
    )
    _persist(session, result, document_id=document_id, event_id=event_id, model=adapter.model)
    maybe_enqueue_review(session, result, task)
    return result


def _dispatch(
    adapter: JevAdapter,
    task: JevTaskDefinition,
    *,
    input_id: str,
    text: str,
    raise_if_missing: bool,
) -> JevCallResult:
    if task.kind is JevTaskKind.CHOICE:
        return adapter.choice(
            task_id=task.task_id,
            input_id=input_id,
            text=text,
            labels=list(task.labels),
            task_version=task.version,
            raise_if_missing=raise_if_missing,
        )
    if task.kind is JevTaskKind.SCORE:
        return adapter.score(
            task_id=task.task_id,
            input_id=input_id,
            text=text,
            scale=task.score_scale,
            levels=list(task.score_levels) if task.score_levels else None,
            task_version=task.version,
            raise_if_missing=raise_if_missing,
        )
    return adapter.noul(
        task_id=task.task_id,
        input_id=input_id,
        text=text,
        task_version=task.version,
        raise_if_missing=raise_if_missing,
    )


def _envelope(task: JevTaskDefinition, input_id: str, remote: JevCallResult) -> dict[str, Any]:
    return {
        "task_id": task.task_id,
        "task_version": task.version,
        "input_id": input_id,
        "result": remote.result,
        "confidence": remote.confidence,
        "unknown_fields": remote.unknown_fields or [],
        "validation_status": remote.validation_status or "ok",
    }


def _persist(
    session: Any,
    result: JevCallResult,
    *,
    document_id: str | None,
    event_id: str | None,
    model: str | None,
) -> None:
    if session is None:
        return
    log_jev_call(
        session,
        result,
        document_id=document_id,
        event_id=event_id,
        model_name=model or None,
        model_version=model or None,
        created_at=datetime.now(timezone.utc),
    )
