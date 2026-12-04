from pathlib import Path

from indusradar.doctor import run_doctor
from indusradar.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


def test_doctor_ok_without_llm_key(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("INDUSRADAR_JEV_API_KEY", raising=False)
    db = tmp_path / "doctor.db"
    settings = Settings(
        database_url=f"sqlite+pysqlite:///{db}",
        watchlist_path=str(ROOT / "config" / "watchlist.yaml"),
        sources_path=str(ROOT / "config" / "sources.example.yaml"),
        llm_api_key="",
        llm_provider="deepseek",
        jev_api_key="",
    )
    report = run_doctor(settings)
    assert report.ok
    names = {c.name: c for c in report.checks}
    assert names["llm"].ok
    assert "not configured" in names["llm"].detail
    assert "key=" in names["llm"].detail
    # never leak a fake secret if somehow set empty-looking
    assert "sk-" not in names["llm"].detail
    assert names["jev"].ok
    assert "JEV_API_KEY not configured" in names["jev"].detail
