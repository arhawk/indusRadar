"""Jev adapter soft-fail + .env upsert (no real network / secrets)."""

from __future__ import annotations

from indusradar.jev.adapter import JevAdapter, JevNotConfiguredError, JevTaskKind
from indusradar.jev.env_file import (
    ENV_JEV_API_KEY,
    ENV_JEV_BASE_URL,
    ENV_JEV_MODEL,
    read_jev_env,
    upsert_env_keys,
)
from indusradar.settings import Settings, clear_settings_cache


def test_adapter_soft_fail_without_key(monkeypatch, tmp_path):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("INDUSRADAR_JEV_API_KEY", raising=False)
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {
            ENV_JEV_API_KEY: "",
            ENV_JEV_BASE_URL: "https://api.jev.ai",
            ENV_JEV_MODEL: "",
        },
    )
    clear_settings_cache()
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="",
        jev_base_url="https://api.jev.ai",
        jev_model="",
    )
    adapter = JevAdapter(settings)
    assert not adapter.configured
    choice = adapter.choice(task_id="J01", input_id="doc-1", text="hello", labels=["A", "B"])
    score = adapter.score(task_id="J06", input_id="doc-1", text="hello")
    noul = adapter.noul(task_id="J09", input_id="doc-1", text="hello")
    for result in (choice, score, noul):
        assert result.validation_status == "not_configured"
        assert not result.ok
        assert result.result is None
        assert "JEV_API_KEY" in (result.error or "")
    assert choice.task_kind is JevTaskKind.CHOICE


def test_adapter_raise_if_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("INDUSRADAR_JEV_API_KEY", raising=False)
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {
            ENV_JEV_API_KEY: "",
            ENV_JEV_BASE_URL: "https://api.jev.ai",
            ENV_JEV_MODEL: "",
        },
    )
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="",
    )
    adapter = JevAdapter(settings)
    try:
        adapter.choice(
            task_id="J01",
            input_id="x",
            text="t",
            labels=["A"],
            raise_if_missing=True,
        )
        raise AssertionError("expected JevNotConfiguredError")
    except JevNotConfiguredError:
        pass


def test_adapter_http_soft_fails_on_transport_error(tmp_path, monkeypatch):
    """Key present → real System One HTTP; transport errors soft-fail (no pipeline crash)."""
    settings = Settings(
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="test-key-not-real",
        jev_base_url="https://api.typesafe.ai",
        jev_model="jev-latest",
    )
    adapter = JevAdapter(settings)
    assert adapter.configured
    assert adapter.systemone_url() == "https://api.typesafe.ai/v1/systemone"

    def _boom(**_kwargs):
        raise RuntimeError("simulated transport failure")

    monkeypatch.setattr(adapter, "_post_systemone", _boom)
    result = adapter.noul(task_id="J09", input_id="e1", text="order evidence?")
    assert result.validation_status == "error"
    assert result.result is None
    assert "systemone" in (result.error or "").lower() or "failed" in (result.error or "").lower()


def test_systemone_url_resolution():
    settings = Settings(
        _env_file=None,
        jev_api_key="x",
        jev_base_url="https://api.typesafe.ai",
        jev_model="jev-latest",
    )
    adapter = JevAdapter(settings)
    assert adapter.systemone_url() == "https://api.typesafe.ai/v1/systemone"
    adapter.base_url = "https://api.typesafe.ai/v1"
    assert adapter.systemone_url() == "https://api.typesafe.ai/v1/systemone"
    adapter.base_url = "https://api.typesafe.ai/v1/systemone"
    assert adapter.systemone_url() == "https://api.typesafe.ai/v1/systemone"


def test_upsert_env_keys_preserves_other_lines(tmp_path, monkeypatch):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("JEV_BASE_URL", raising=False)
    monkeypatch.delenv("JEV_MODEL", raising=False)
    root = tmp_path
    env = root / ".env"
    env.write_text(
        "INDUSRADAR_ENV=dev\nJEV_API_KEY=\nINDUSRADAR_LLM_API_KEY=keep-me\n",
        encoding="utf-8",
    )
    path = upsert_env_keys(
        {
            ENV_JEV_API_KEY: "abc",
            ENV_JEV_BASE_URL: "https://x.test",
            ENV_JEV_MODEL: "m1",
        },
        repo_root=root,
        create_from_example=False,
    )
    text = path.read_text(encoding="utf-8")
    assert "INDUSRADAR_ENV=dev" in text
    assert "INDUSRADAR_LLM_API_KEY=keep-me" in text
    assert "JEV_API_KEY=abc" in text
    assert "JEV_BASE_URL=https://x.test" in text
    assert "JEV_MODEL=m1" in text
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("JEV_BASE_URL", raising=False)
    monkeypatch.delenv("JEV_MODEL", raising=False)
    vals = read_jev_env(root)
    assert vals[ENV_JEV_API_KEY] == "abc"
