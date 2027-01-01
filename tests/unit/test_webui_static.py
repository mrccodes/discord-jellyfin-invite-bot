from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from usherr.state import Repository
from usherr.webui.app import STATIC_DIR, create_app
from usherr.webui.auth import SessionManager


class _MinimalRuntime:
    def __init__(self, repo: Repository) -> None:
        self.session_manager = SessionManager(b"static-test-secret", repo)


async def _make_client(tmp_path: Path) -> tuple[TestClient, Repository]:
    repo = Repository(tmp_path / "usherr.db")
    await repo.initialize()
    runtime = _MinimalRuntime(repo)
    client = TestClient(create_app(runtime))
    return client, repo


async def test_bundled_static_files_are_present() -> None:
    index_file = STATIC_DIR / "index.html"
    assert index_file.is_file()
    index_html = index_file.read_text(encoding="utf-8")
    assert 'id="root"' in index_html

    assets_dir = STATIC_DIR / "assets"
    assert assets_dir.is_dir()
    asset_files = [path for path in assets_dir.iterdir() if path.is_file()]
    assert asset_files


async def test_create_app_serves_spa_and_api(tmp_path: Path) -> None:
    client, repo = await _make_client(tmp_path)
    try:
        index_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

        root = client.get("/")
        assert root.status_code == 200
        assert root.headers["content-type"].startswith("text/html")
        assert "no-store" in root.headers.get("cache-control", "")
        assert 'id="root"' in root.text

        def normalize(text: str) -> str:
            return text.replace("\r\n", "\n").replace("\r", "\n")

        assert normalize(root.text) == normalize(index_html)

        for spa_path in ("/webhooks", "/docs", "/docs/setup-walkthrough", "/setup"):
            response = client.get(spa_path)
            assert response.status_code == 200, (spa_path, response.status_code)
            assert response.headers["content-type"].startswith("text/html")
            assert 'id="root"' in response.text, spa_path

        asset = next(path for path in (STATIC_DIR / "assets").iterdir() if path.is_file())
        asset_response = client.get(f"/assets/{asset.name}")
        assert asset_response.status_code == 200
        assert asset_response.content == asset.read_bytes()
        assert "no-store" not in asset_response.headers.get("cache-control", "")

        session = client.get("/api/session")
        assert session.status_code == 200
        assert session.json()["bootstrapped"] is False
        assert session.json()["authenticated"] is False
        assert session.json()["csrf_token"] == ""

        # API endpoints require authentication; bootstrap creates the first admin.
        assert client.get("/api/docs").status_code == 401
        bootstrap = client.post(
            "/api/auth/bootstrap",
            json={"username": "admin", "password": "admin-password-123"},
        )
        assert bootstrap.status_code == 200, bootstrap.text
        assert bootstrap.json()["csrf_token"]

        docs = client.get("/api/docs")
        assert docs.status_code == 200
        slugs = {entry["slug"] for entry in docs.json()}
        assert "index" in slugs

        missing_api = client.get("/api/does-not-exist")
        assert missing_api.status_code == 404
        assert missing_api.headers["content-type"].startswith("application/json")
        assert client.get("/api").status_code == 404
    finally:
        await repo.close()


async def test_create_app_falls_back_to_built_in_html_without_static(tmp_path: Path) -> None:
    repo = Repository(tmp_path / "usherr.db")
    await repo.initialize()
    try:
        runtime: Any = _MinimalRuntime(repo)
        runtime.static_dir = tmp_path / "missing-static"
        client = TestClient(create_app(runtime))
        response = client.get("/")
        assert response.status_code == 200
        assert "/api/docs" in response.text
    finally:
        await repo.close()
