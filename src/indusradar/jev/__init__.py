"""Jev structured-judgment layer (Phase 0 scaffold).

Business code must call through ``JevAdapter`` only — never raw HTTP details.
J01–J10 task registry lands in a later phase; this package ships adapter stubs.
"""

from indusradar.jev.adapter import (
    JevAdapter,
    JevCallResult,
    JevNotConfiguredError,
    JevTaskKind,
)
from indusradar.jev.env_file import (
    ENV_JEV_API_KEY,
    ENV_JEV_BASE_URL,
    ENV_JEV_MODEL,
    open_env_in_editor,
    read_jev_env,
    upsert_env_keys,
)

__all__ = [
    "ENV_JEV_API_KEY",
    "ENV_JEV_BASE_URL",
    "ENV_JEV_MODEL",
    "JevAdapter",
    "JevCallResult",
    "JevNotConfiguredError",
    "JevTaskKind",
    "open_env_in_editor",
    "read_jev_env",
    "upsert_env_keys",
]
