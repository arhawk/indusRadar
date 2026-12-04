"""Jev adapter soft-fail + .env upsert (no real network / secrets)."""

from __future__ import annotations

from indusradar.jev.adapter import JevAdapter, JevNotConfiguredError, JevTaskKind
from indusradar.jev.env_file import (
    DEFAULT_JEV_BASE_URL,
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
            ENV_JEV_BASE_URL: "https://www.jevai.org",
            ENV_JEV_MODEL: "",
        },
    )
    clear_settings_cache()
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="",
        jev_base_url="https://www.jevai.org",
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
            ENV_JEV_BASE_URL: "https://www.jevai.org",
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
    """Key present → real Decisions HTTP; transport errors soft-fail (no pipeline crash)."""
    settings = Settings(
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="test-key-not-real",
        jev_base_url="https://www.jevai.org",
        jev_model="jev-latest",
    )
    adapter = JevAdapter(settings)
    assert adapter.configured
    assert adapter.model == "typesafe-ai/jev"  # legacy alias normalized
    assert adapter.decisions_url() == "https://www.jevai.org/api/v1/decisions"

    def _boom(**_kwargs):
        raise RuntimeError("simulated transport failure")

    monkeypatch.setattr(adapter, "_post_decisions", _boom)
    result = adapter.noul(task_id="J09", input_id="e1", text="order evidence?")
    assert result.validation_status == "error"
    assert result.result is None
    assert "decisions" in (result.error or "").lower() or "failed" in (result.error or "").lower()


def test_decisions_url_resolution():
    settings = Settings(
        _env_file=None,
        jev_api_key="x",
        jev_base_url="https://www.jevai.org",
        jev_model="typesafe-ai/jev",
    )
    adapter = JevAdapter(settings)
    assert adapter.decisions_url() == "https://www.jevai.org/api/v1/decisions"
    adapter.base_url = "https://www.jevai.org/api/v1"
    assert adapter.decisions_url() == "https://www.jevai.org/api/v1/decisions"
    adapter.base_url = "https://www.jevai.org/api/v1/decisions"
    assert adapter.decisions_url() == "https://www.jevai.org/api/v1/decisions"
    assert DEFAULT_JEV_BASE_URL == "https://www.jevai.org"


def test_model_alias_normalization(tmp_path):
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="x",
        jev_base_url="https://www.jevai.org",
        jev_model="jev-latest",
    )
    assert JevAdapter(settings).model == "typesafe-ai/jev"


def test_adapter_maps_choice_from_envelope(tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="test-key",
        jev_base_url="https://www.jevai.org",
        jev_model="jev-latest",
    )
    adapter = JevAdapter(settings)

    def _fake(**_kwargs):
        return {
            "decision": "ADVANCED_PACKAGING",
            "answers": {
                "q": {
                    "choice": "ADVANCED_PACKAGING",
                    "confidence": 0.91,
                    "probabilities": {"ADVANCED_PACKAGING": 0.91, "OTHER": 0.09},
                }
            },
        }

    monkeypatch.setattr(adapter, "_post_decisions", _fake)
    result = adapter.choice(
        task_id="J01",
        input_id="doc-1",
        text="台积电扩产先进封装",
        labels=["ADVANCED_PACKAGING", "OTHER", "UNKNOWN"],
    )
    assert result.ok
    assert result.result["label"] == "ADVANCED_PACKAGING"
    assert result.confidence == 0.91
    assert result.raw.get("code") == 0


def test_adapter_soft_fails_on_nonzero_code(tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 't.db'}",
        jev_api_key="test-key",
        jev_base_url="https://www.jevai.org",
    )
    adapter = JevAdapter(settings)

    def _fake(**_kwargs):
        raise RuntimeError("jev decisions code=401: unauthorized")

    monkeypatch.setattr(adapter, "_post_decisions", _fake)
    result = adapter.choice(
        task_id="J01",
        input_id="x",
        text="t",
        labels=["A", "B"],
    )
    assert result.validation_status == "error"
    assert result.result is None
    assert "code=401" in (result.error or "")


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
