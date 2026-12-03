from pathlib import Path
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings, normalize_database_url
from app.main import create_app


def test_normalize_database_url_for_railway():
    assert (
        normalize_database_url("postgres://user:pass@host:5432/railway")
        == "postgresql+psycopg://user:pass@host:5432/railway"
    )
    assert (
        normalize_database_url("postgresql://user:pass@host:5432/railway")
        == "postgresql+psycopg://user:pass@host:5432/railway"
    )
    assert (
        normalize_database_url("postgresql+psycopg://user:pass@host:5432/railway")
        == "postgresql+psycopg://user:pass@host:5432/railway"
    )
    assert normalize_database_url("sqlite:///./local.db") == "sqlite:///./local.db"

    settings = Settings(DATABASE_URL="postgres://u:p@db.railway.internal:5432/railway")
    assert settings.DATABASE_URL == "postgresql+psycopg://u:p@db.railway.internal:5432/railway"


def test_static_frontend_spa_serving(tmp_path: Path, monkeypatch, client):
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    (tmp_path / "index.html").write_text("<html><title>PACT SPA</title></html>")
    (assets_dir / "app.js").write_text("console.log('pact');")

    monkeypatch.setenv("STATIC_FRONTEND_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        app = create_app()
        with TestClient(app) as spa_client:
            # Root & deep client-side routes serve index.html
            r_root = spa_client.get("/")
            assert r_root.status_code == 200
            assert "PACT SPA" in r_root.text

            r_deep = spa_client.get("/tasks/tsk_123")
            assert r_deep.status_code == 200
            assert "PACT SPA" in r_deep.text

            # Static asset serves cleanly
            r_asset = spa_client.get("/assets/app.js")
            assert r_asset.status_code == 200
            assert "console.log('pact')" in r_asset.text

            # Health & unknown API routes are NOT swallowed by SPA catch-all
            r_health = spa_client.get("/health")
            assert r_health.status_code == 200
            assert r_health.json()["status"] == "ok"

            r_api_404 = spa_client.get("/api/v1/nonexistent")
            assert r_api_404.status_code == 404
    finally:
        monkeypatch.delenv("STATIC_FRONTEND_DIR", raising=False)
        get_settings.cache_clear()
