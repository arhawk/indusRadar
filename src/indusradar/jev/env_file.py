"""Local ``.env`` helpers for Jev keys — never commit secrets."""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path

from indusradar.settings import REPO_ROOT

ENV_JEV_API_KEY = "JEV_API_KEY"
ENV_JEV_BASE_URL = "JEV_BASE_URL"
ENV_JEV_MODEL = "JEV_MODEL"
# Optional alias for the same OpenCode console key (primary remains JEV_API_KEY).
ENV_OPENCODE_API_KEY = "OPENCODE_API_KEY"

# OpenCode Console SystemOne endpoint (full POST URL).
# Docs: https://opencode.ai/docs/console/api/inference
DEFAULT_JEV_BASE_URL = "https://opencode.ai/inference/systemone/v1/systemone"
# Free Jev id (live catalog). Paid examples on the same page include jev-1.14.
DEFAULT_JEV_MODEL = "jev-1.13-free"


def env_path(repo_root: Path | None = None) -> Path:
    return (repo_root or REPO_ROOT) / ".env"


def read_jev_env(repo_root: Path | None = None) -> dict[str, str]:
    """Read Jev-related keys from process env + local ``.env`` (no secret logging)."""
    path = env_path(repo_root)
    file_vals: dict[str, str] = {}
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            if key in {
                ENV_JEV_API_KEY,
                ENV_JEV_BASE_URL,
                ENV_JEV_MODEL,
                ENV_OPENCODE_API_KEY,
            }:
                file_vals[key] = value.strip().strip('"').strip("'")
    # Prefer JEV_API_KEY; fall back to OPENCODE_API_KEY (same OpenCode console key).
    api_key = (
        os.environ.get(ENV_JEV_API_KEY)
        or file_vals.get(ENV_JEV_API_KEY)
        or os.environ.get(ENV_OPENCODE_API_KEY)
        or file_vals.get(ENV_OPENCODE_API_KEY)
        or ""
    ).strip()
    return {
        ENV_JEV_API_KEY: api_key,
        ENV_JEV_BASE_URL: (
            os.environ.get(ENV_JEV_BASE_URL)
            or file_vals.get(ENV_JEV_BASE_URL)
            or DEFAULT_JEV_BASE_URL
        ).strip(),
        ENV_JEV_MODEL: (os.environ.get(ENV_JEV_MODEL) or file_vals.get(ENV_JEV_MODEL) or DEFAULT_JEV_MODEL).strip(),
    }


def upsert_env_keys(
    updates: dict[str, str],
    *,
    repo_root: Path | None = None,
    create_from_example: bool = True,
) -> Path:
    """Upsert keys in local ``.env`` without rewriting unrelated lines.

    Creates ``.env`` from ``.env.example`` when missing (if example exists).
    Never prints secret values.
    """
    root = repo_root or REPO_ROOT
    path = env_path(root)
    example = root / ".env.example"
    if not path.exists():
        if create_from_example and example.exists():
            path.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            path.write_text(
                "# indusRadar local secrets — never commit\n",
                encoding="utf-8",
            )

    lines = path.read_text(encoding="utf-8").splitlines()
    found: set[str] = set()
    out: list[str] = []
    for raw in lines:
        stripped = raw.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                out.append(f"{key}={updates[key]}")
                found.add(key)
                continue
        out.append(raw)

    missing = [k for k in updates if k not in found]
    if missing:
        if out and out[-1].strip():
            out.append("")
        out.append("# Jev structured judgment (local only)")
        for key in missing:
            out.append(f"{key}={updates[key]}")

    path.write_text("\n".join(out) + "\n", encoding="utf-8")

    # Keep the current process in sync for immediate soft checks.
    for key, value in updates.items():
        if value:
            os.environ[key] = value
        elif key in os.environ:
            os.environ.pop(key, None)
    return path


def open_env_in_editor(repo_root: Path | None = None) -> tuple[bool, str]:
    """Best-effort open ``.env`` in the default Mac editor / OS opener.

    Returns ``(ok, message)``. Does not create secrets.
    """
    path = env_path(repo_root)
    if not path.exists():
        upsert_env_keys(
            {
                ENV_JEV_API_KEY: "",
                ENV_JEV_BASE_URL: DEFAULT_JEV_BASE_URL,
                ENV_JEV_MODEL: DEFAULT_JEV_MODEL,
            },
            repo_root=repo_root,
        )
    try:
        system = platform.system()
        if system == "Darwin":
            subprocess.run(["open", str(path)], check=False)
        elif system == "Windows":
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
        return True, f"Opened {path}"
    except Exception as exc:  # noqa: BLE001
        return False, f"Could not open {path}: {exc}"
