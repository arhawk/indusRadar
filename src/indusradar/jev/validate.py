"""JSON Schema validation for Jev task envelopes."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from jsonschema import Draft202012Validator

from indusradar.settings import REPO_ROOT

SCHEMA_DIR = REPO_ROOT / "schemas" / "jev"


@lru_cache(maxsize=32)
def _load_schema(name: str) -> dict[str, Any]:
    path = SCHEMA_DIR / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"Jev schema missing: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def validate_task_envelope(schema_name: str, envelope: dict[str, Any]) -> tuple[bool, list[str]]:
    """Validate unified envelope (task_id/result/confidence/...) against task schema."""
    try:
        schema = _load_schema(schema_name)
    except FileNotFoundError as exc:
        return False, [str(exc)]
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(envelope), key=lambda e: list(e.path))
    if not errors:
        return True, []
    messages = []
    for err in errors[:20]:
        path = ".".join(str(p) for p in err.path) or "(root)"
        messages.append(f"{path}: {err.message}")
    return False, messages
