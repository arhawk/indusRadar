"""Jev adapter soft-fail + .env upsert (no real network / secrets)."""

from __future__ import annotations

from indusradar.jev.adapter import JevAdapter, JevNotConfiguredError, JevTaskKind
from indusradar.jev.env_file import (
    DEFAULT_JEV_BASE_URL,
    DEFAULT_JEV_MODEL,
    ENV_JEV_API_KEY,
    ENV_JEV_BASE_URL,
    ENV_JEV_MODEL,
    read_jev_env,
    upsert_env_keys,
)
from indusradar.settings import Settings, clear_settings_cache


def test_adapter_soft_fail_without_key_on_paid_model(monkeypatch, tmp_path):
    """Paid Jev ids still require a key; free ids may call keyless."""
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("INDUSRADAR_JEV_API_KEY", raising=False)
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {
            ENV_JEV_API_KEY: "",
            ENV_JEV_BASE_URL: DEFAULT_JEV_BASE_URL,
            ENV_JEV_MODEL: "jev-1.13",
        },
    )
    clear_settings_cache()
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="",
        jev_base_url=DEFAULT_JEV_BASE_URL,
        jev_model="jev-1.13",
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


def test_free_model_configured_without_key(tmp_path, monkeypatch):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {
            ENV_JEV_API_KEY: "",
            ENV_JEV_BASE_URL: DEFAULT_JEV_BASE_URL,
            ENV_JEV_MODEL: DEFAULT_JEV_MODEL,
        },
    )
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="",
        jev_base_url=DEFAULT_JEV_BASE_URL,
        jev_model=DEFAULT_JEV_MODEL,
    )
    assert JevAdapter(settings).configured


def test_adapter_raise_if_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("INDUSRADAR_JEV_API_KEY", raising=False)
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {
            ENV_JEV_API_KEY: "",
            ENV_JEV_BASE_URL: DEFAULT_JEV_BASE_URL,
            ENV_JEV_MODEL: "jev-1.13",
        },
    )
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="",
        jev_model="jev-1.13",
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
    """Key present → real SystemOne HTTP; transport errors soft-fail (no pipeline crash)."""
    settings = Settings(
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="test-key-not-real",
        jev_base_url=DEFAULT_JEV_BASE_URL,
        jev_model="jev-latest",
    )
    adapter = JevAdapter(settings)
    assert adapter.configured
    assert adapter.model == DEFAULT_JEV_MODEL  # legacy alias normalized
    assert adapter.systemone_url() == DEFAULT_JEV_BASE_URL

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
        jev_base_url=DEFAULT_JEV_BASE_URL,
        jev_model=DEFAULT_JEV_MODEL,
    )
    adapter = JevAdapter(settings)
    assert adapter.systemone_url() == DEFAULT_JEV_BASE_URL
    adapter.base_url = "https://opencode.ai/inference/systemone/v1"
    assert adapter.systemone_url() == "https://opencode.ai/inference/systemone/v1/systemone"
    adapter.base_url = "https://opencode.ai/zen/v1"
    assert adapter.systemone_url() == "https://opencode.ai/zen/v1/systemone"
    assert DEFAULT_JEV_BASE_URL.endswith("/systemone")
    assert DEFAULT_JEV_MODEL == "jev-1.13-free"


def test_model_alias_normalization(tmp_path):
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="x",
        jev_base_url=DEFAULT_JEV_BASE_URL,
        jev_model="jev-latest",
    )
    assert JevAdapter(settings).model == DEFAULT_JEV_MODEL


def test_adapter_maps_choice_from_systemone(tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="test-key",
        jev_base_url=DEFAULT_JEV_BASE_URL,
        jev_model="jev-1.13-free",
    )
    adapter = JevAdapter(settings)

    def _fake(**_kwargs):
        return {
            "model": "jev-1.13-free",
            "answers": {
                "q": {
                    "choice": "ADVANCED_PACKAGING",
                    "confidence": 0.91,
                    "probabilities": {"ADVANCED_PACKAGING": 0.91, "OTHER": 0.09},
                }
            },
        }

    monkeypatch.setattr(adapter, "_post_systemone", _fake)
    result = adapter.choice(
        task_id="J01",
        input_id="doc-1",
        text="台积电扩产先进封装",
        labels=["ADVANCED_PACKAGING", "OTHER", "UNKNOWN"],
    )
    assert result.ok
    assert result.result["label"] == "ADVANCED_PACKAGING"
    assert result.confidence == 0.91
    assert result.raw.get("model") == "jev-1.13-free"


def test_adapter_soft_fails_on_http_error(tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="test-key",
        jev_base_url=DEFAULT_JEV_BASE_URL,
    )
    adapter = JevAdapter(settings)

    def _fake(**_kwargs):
        raise RuntimeError("jev systemone HTTP 401: unauthorized")

    monkeypatch.setattr(adapter, "_post_systemone", _fake)
    result = adapter.choice(
        task_id="J01",
        input_id="x",
        text="t",
        labels=["A", "B"],
    )
    assert result.validation_status == "error"
    assert result.result is None
    assert "401" in (result.error or "")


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
