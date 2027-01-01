from __future__ import annotations

import asyncio
import socket
import time
from pathlib import Path

import httpx
import pytest

from usherr.config import Settings
from usherr.webui.runtime import UsherrRuntime

_LEGACY_ENV_NAMES = (
    "DISCORD_TOKEN",
    "GUILD_ID",
    "INVITES_CHANNEL_ID",
    "HIDE_INVITE_CHANNEL",
    "AUTO_INVITE",
    "USER_DEFAULT_DISCORD_ROLE_ID",
    "ALLOWED_ROLE_IDS",
    "ADMIN_CHANNEL_ID",
    "SELF_SERVE",
    "WATCH_ROLE_IDS",
    "WIZARR_URL",
    "WIZARR_PUBLIC_URL",
    "WIZARR_API_KEY",
    "WIZARR_SERVER_IDS",
    "WIZARR_LIBRARY_IDS",
    "WIZARR_EXPIRES_DAYS",
    "WIZARR_DURATION",
    "WIZARR_ALLOW_DOWNLOADS",
    "WIZARR_ALLOW_LIVE_TV",
    "JELLYFIN_URL",
    "JELLYFIN_API_KEY",
    "SEERR_URL",
    "SEERR_API_KEY",
    "QUESTORR_URL",
    "QUESTORR_USERNAME",
    "QUESTORR_PASSWORD",
    "POLL_INTERVAL",
    "MAX_DURATION_DAYS",
    "GUESTPASS_EXPIRY_ACTION",
    "KICK_DELETE_SEERR",
    "WEBHOOKS_FILE",
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _wait_for_server(runtime: UsherrRuntime, run_task: asyncio.Task[None]) -> None:
    deadline = time.monotonic() + 10.0
    while runtime.server is None or not runtime.server.started:
        if run_task.done():
            run_task.result()
            raise AssertionError("runtime exited before the Web UI server started")
        if time.monotonic() > deadline:
            raise AssertionError("Web UI server did not start in time")
        await asyncio.sleep(0.01)


async def test_runtime_serves_spa_and_api_on_ephemeral_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("USHERR_ENCRYPTION_KEY", *_LEGACY_ENV_NAMES):
        monkeypatch.delenv(name, raising=False)
    port = _free_port()
    monkeypatch.setenv("WEB_UI_PORT", str(port))
    bootstrap = Settings(data_dir=tmp_path / "data", web_ui_port=port)

    runtime = UsherrRuntime(bootstrap)
    run_task = asyncio.create_task(runtime.run(), name="smoke-runtime")
    try:
        await _wait_for_server(runtime, run_task)
        base_url = f"http://127.0.0.1:{port}"
        async with httpx.AsyncClient(base_url=base_url, timeout=5.0) as client:
            session = await client.get("/api/session")
            assert session.status_code == 200, session.text
            assert session.json()["bootstrapped"] is False
            assert session.json()["authenticated"] is False

            bootstrap = await client.post(
                "/api/auth/bootstrap",
                json={"username": "admin", "password": "admin-password-123"},
            )
            assert bootstrap.status_code == 200, bootstrap.text
            assert bootstrap.json()["csrf_token"]
            assert bootstrap.json()["authenticated"] is True

            docs = await client.get("/api/docs")
            assert docs.status_code == 200, docs.text
            assert any(entry["slug"] == "index" for entry in docs.json())

            settings = await client.get("/api/settings")
            assert settings.status_code == 200, settings.text
            assert "groups" in settings.json()

            setup_state = await client.get("/api/setup/state")
            assert setup_state.status_code == 200, setup_state.text
            assert "step" in setup_state.json()

            webhooks = await client.get("/api/webhooks")
            assert webhooks.status_code == 200, webhooks.text
            assert isinstance(webhooks.json(), list)

            root = await client.get("/")
            assert root.status_code == 200, root.text
            assert root.headers["content-type"].startswith("text/html")
            assert 'id="root"' in root.text

            spa = await client.get("/webhooks")
            assert spa.status_code == 200, spa.text
            assert 'id="root"' in spa.text
    finally:
        await runtime.stop()
        await asyncio.wait_for(run_task, timeout=5.0)

    assert runtime.repo is None
    assert runtime.session is None
    assert runtime.server is not None and runtime.server.should_exit is True
