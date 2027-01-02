from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import aiohttp
import discord
import pytest
from aioresponses import aioresponses

import usherr.i18n as i18n_module
import usherr.webui.jobs as jobs_module
from usherr.secrets import SecretKeyError
from usherr.webui.jobs import JobManager

SYNTH_LOCALE = "qaa-QZ"

_SYNTH_JOB_CATALOG = {
    "jobs": {
        "discord": {
            "invalidToken": "QAA-INVALID-TOKEN",
            "rejectedToken": "QAA-REJECTED",
            "tokenLabel": "QAA-TOKEN-LABEL",
            "tokenMissing": "QAA-TOKEN-MISSING",
        },
        "wizarr": {
            "notConfigured": "QAA-WIZARR-NOT-CONFIGURED",
        },
    }
}


def _install_synthetic_job_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        i18n_module,
        "_CATALOGS",
        {
            "en": {"api": {}},
            SYNTH_LOCALE: {"api": _SYNTH_JOB_CATALOG},
        },
    )


class FakeConfigStore:
    def __init__(self, settings: Any) -> None:
        self.settings = settings
        self.get_calls = 0
        self.enable_calls = 0
        self.delay = 0.0
        self.raise_encryption: Exception | None = None

    async def get_settings(self) -> Any:
        self.get_calls += 1
        return self.settings

    async def enable_encryption(self) -> int:
        if self.raise_encryption is not None:
            raise self.raise_encryption
        if self.delay:
            await asyncio.sleep(self.delay)
        self.enable_calls += 1
        return 3


class FakeRepo:
    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {}
        self.by_name: dict[str, dict[str, Any]] = {}

    async def get_webhook(self, webhook_id: int) -> dict[str, Any] | None:
        return self.rows.get(webhook_id)

    async def get_webhook_by_name(self, name: str) -> dict[str, Any] | None:
        return self.by_name.get(name)


class FakeWebhooks:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.result = (True, "HTTP 200")
        self.error: Exception | None = None

    async def send_test_event(self, name: str) -> tuple[bool, str]:
        self.calls.append(name)
        if self.error is not None:
            raise self.error
        return self.result


def _runtime(
    settings: Any,
    session: Any,
    *,
    store: FakeConfigStore | None = None,
    repo: FakeRepo | None = None,
    webhooks: FakeWebhooks | None = None,
) -> Any:
    return SimpleNamespace(
        settings=settings,
        config_store=store or FakeConfigStore(settings),
        session=session,
        repo=repo or FakeRepo(),
        webhooks=webhooks or FakeWebhooks(),
    )


async def _wait(manager: JobManager, job_id: str, timeout: float = 5.0) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        job = manager.get(job_id)
        if job is not None and job["status"] in ("done", "failed"):
            return job
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"job {job_id} did not finish: {job}")
        await asyncio.sleep(0.005)


async def test_job_lifecycle_success_and_lookup(aiohttp_session, settings) -> None:
    manager = JobManager(_runtime(settings, aiohttp_session))
    job_id = await manager.submit("test_seerr")
    assert job_id.startswith("job_")
    with aioresponses() as mocked:
        mocked.get(
            f"{settings.seerr_api_url}/user?take=1",
            payload={"results": []},
            status=200,
        )
        job = await _wait(manager, job_id)
    assert job["kind"] == "test_seerr"
    assert job["status"] == "done"
    assert job["progress"] == 100
    assert job["result"]["ok"] is True
    assert job["error"] is None
    assert manager.get(job_id) == job
    assert manager.get("missing") is None
    assert manager.list_jobs() == [job]

    with pytest.raises(ValueError, match="unknown job kind"):
        await manager.submit("not_a_kind")


async def test_check_discord_guild_401_invalid_token(aiohttp_session, settings) -> None:
    for kind in ("check_discord_guild", "test_discord"):
        manager = JobManager(_runtime(settings, aiohttp_session))
        with aioresponses() as mocked:
            mocked.get(
                "https://discord.com/api/v10/users/@me",
                body="401: Unauthorized",
                status=401,
            )
            job = await _wait(manager, await manager.submit(kind))
        assert job["status"] == "failed"
        result = job["result"]
        assert result["ok"] is False
        assert "Invalid Discord bot token (401 Unauthorized)" in result["error"]
        assert "invite_url" in result and result["invite_url"] is None
        assert result["checks"] == [
            {
                "label": "Bot token",
                "ok": False,
                "detail": "Discord rejected the token (401 Unauthorized).",
            }
        ]
        assert job["error"] == result["error"]


async def test_check_discord_guild_403_missing_access(aiohttp_session, settings) -> None:
    manager = JobManager(_runtime(settings, aiohttp_session))
    with aioresponses() as mocked:
        mocked.get(
            "https://discord.com/api/v10/users/@me",
            payload={"id": "42", "username": "usherr-bot"},
            status=200,
        )
        mocked.get(
            f"https://discord.com/api/v10/guilds/{settings.guild_id}",
            payload={"message": "Missing Access", "code": 50001},
            status=403,
        )
        job = await _wait(manager, await manager.submit("check_discord_guild"))
    assert job["status"] == "failed"
    result = job["result"]
    assert result["ok"] is False
    assert "Missing Access (50001)" in result["error"]
    assert f"guild {settings.guild_id}" in result["error"]
    assert "applications.commands" in result["error"]
    assert result["guild_id"] == settings.guild_id
    assert (
        result["invite_url"]
        == "https://discord.com/oauth2/authorize?client_id=42&scope=bot+applications.commands"
        f"&permissions={discord.Permissions(view_channel=True, send_messages=True, manage_roles=True, kick_members=True).value}"
    )
    checks = {check["label"]: check for check in result["checks"]}
    assert checks["Bot token"]["ok"] is True
    assert checks["Guild membership/access"]["ok"] is False


async def test_check_discord_guild_missing_permissions(aiohttp_session, settings) -> None:
    manager = JobManager(_runtime(settings, aiohttp_session))
    every_one_permissions = discord.Permissions(
        view_channel=True, send_messages=True, manage_roles=True
    ).value
    with aioresponses() as mocked:
        mocked.get(
            "https://discord.com/api/v10/users/@me",
            payload={"id": "42", "username": "usherr-bot"},
            status=200,
        )
        mocked.get(
            f"https://discord.com/api/v10/guilds/{settings.guild_id}",
            payload={
                "id": str(settings.guild_id),
                "name": "Test Guild",
                "roles": [
                    {"id": str(settings.guild_id), "permissions": str(every_one_permissions)},
                    {"id": "999", "permissions": "0"},
                ],
            },
            status=200,
        )
        mocked.get(
            f"https://discord.com/api/v10/guilds/{settings.guild_id}/members/@me",
            payload={"roles": ["999"]},
            status=200,
        )
        job = await _wait(manager, await manager.submit("check_discord_guild"))
    assert job["status"] == "failed"
    result = job["result"]
    assert result["ok"] is False
    assert "Kick Members" in result["error"]
    assert "Manage Roles" not in result.get("missing_permissions", [])
    assert result["missing_permissions"] == ["Kick Members"]
    assert result["invite_url"].startswith("https://discord.com/oauth2/authorize?")
    assert result["guild_id"] == settings.guild_id
    checks = {check["label"]: check for check in result["checks"]}
    assert checks["Bot token"]["ok"] is True
    assert checks["Guild membership/access"]["ok"] is True
    assert checks["applications.commands scope"]["ok"] is True
    assert checks["Permission: View Channels"]["ok"] is True
    assert checks["Permission: Send Messages"]["ok"] is True
    assert checks["Permission: Manage Roles"]["ok"] is True
    assert checks["Permission: Kick Members"]["ok"] is False
    assert "Permission: Manage Channels" not in checks


async def test_check_discord_guild_member_fallback_and_happy_path(
    aiohttp_session, settings
) -> None:
    manager = JobManager(_runtime(settings, aiohttp_session))
    full_permissions = discord.Permissions(
        view_channel=True,
        send_messages=True,
        manage_roles=True,
        kick_members=True,
        manage_channels=True,
    ).value
    with aioresponses() as mocked:
        mocked.get(
            "https://discord.com/api/v10/users/@me",
            payload={"id": "42", "username": "usherr-bot"},
            status=200,
        )
        mocked.get(
            f"https://discord.com/api/v10/guilds/{settings.guild_id}",
            payload={
                "id": str(settings.guild_id),
                "name": "Test Guild",
                "roles": [
                    {"id": str(settings.guild_id), "permissions": str(full_permissions)},
                    {"id": "999", "permissions": "0"},
                ],
            },
            status=200,
        )
        mocked.get(
            f"https://discord.com/api/v10/guilds/{settings.guild_id}/members/@me",
            payload={"message": "Unknown Member", "code": 10007},
            status=404,
        )
        mocked.get(
            f"https://discord.com/api/v10/guilds/{settings.guild_id}/members/42",
            payload={"roles": ["999"]},
            status=200,
        )
        job = await _wait(manager, await manager.submit("check_discord_guild"))
    assert job["status"] == "done"
    result = job["result"]
    assert result["ok"] is True
    assert result["username"] == "usherr-bot"
    assert result["bot_id"] == "42"
    assert result["guild_id"] == settings.guild_id
    assert result["guild_name"] == "Test Guild"
    assert result["invite_url"] == (
        "https://discord.com/oauth2/authorize?client_id=42&scope=bot+applications.commands"
        f"&permissions={discord.Permissions(view_channel=True, send_messages=True, manage_roles=True, kick_members=True).value}"
    )
    labels = [check["label"] for check in result["checks"]]
    assert "Bot token" in labels
    assert "Guild membership/access" in labels
    assert "applications.commands scope" in labels
    assert "Permission: View Channels" in labels
    assert "Permission: Send Messages" in labels
    assert "Permission: Manage Roles" in labels
    assert "Permission: Kick Members" in labels
    assert "Permission: Manage Channels" not in labels
    assert all(check["ok"] for check in result["checks"])


async def test_check_discord_guild_legacy_hiding_requires_manage_channels(
    aiohttp_session, make_settings
) -> None:
    settings = make_settings(legacy_hide_channels=(222,))
    manager = JobManager(_runtime(settings, aiohttp_session))
    with aioresponses() as mocked:
        mocked.get(
            "https://discord.com/api/v10/users/@me",
            payload={"id": "42", "username": "usherr-bot"},
            status=200,
        )
        mocked.get(
            f"https://discord.com/api/v10/guilds/{settings.guild_id}",
            payload={
                "id": str(settings.guild_id),
                "name": "Test Guild",
                "roles": [
                    {
                        "id": str(settings.guild_id),
                        "permissions": str(
                            discord.Permissions(
                                view_channel=True,
                                send_messages=True,
                                manage_roles=True,
                                kick_members=True,
                            ).value
                        ),
                    }
                ],
            },
            status=200,
        )
        mocked.get(
            f"https://discord.com/api/v10/guilds/{settings.guild_id}/members/@me",
            payload={"roles": []},
            status=200,
        )
        job = await _wait(manager, await manager.submit("check_discord_guild"))
    assert job["status"] == "failed"
    result = job["result"]
    assert result["missing_permissions"] == ["Manage Channels"]
    expected_perms = discord.Permissions(
        view_channel=True,
        send_messages=True,
        manage_roles=True,
        kick_members=True,
        manage_channels=True,
    ).value
    assert f"permissions={expected_perms}" in result["invite_url"]


async def test_check_discord_guild_without_guild_id_and_errors(
    aiohttp_session, make_settings, caplog: pytest.LogCaptureFixture
) -> None:
    settings = make_settings(guild_id=None)
    manager = JobManager(_runtime(settings, aiohttp_session))
    with aioresponses() as mocked:
        mocked.get(
            "https://discord.com/api/v10/users/@me",
            payload={"id": "42", "username": "usherr-bot"},
            status=200,
        )
        job = await _wait(manager, await manager.submit("check_discord_guild"))
    assert job["status"] == "done"
    result = job["result"]
    assert result["ok"] is True
    assert result["guild_id"] is None
    assert result["invite_url"].startswith("https://discord.com/oauth2/authorize?")
    assert any(
        "No guild ID configured" in check["detail"] and "up to 1 hour" in check["detail"]
        for check in result["checks"]
    )

    manager2 = JobManager(_runtime(make_settings(), aiohttp_session))
    with aioresponses() as mocked:
        mocked.get(
            "https://discord.com/api/v10/users/@me",
            exception=aiohttp.ClientError("network down"),
        )
        job = await _wait(manager2, await manager2.submit("check_discord_guild"))
    assert job["status"] == "failed"
    assert "ClientError" in job["result"]["error"]
    assert "invite_url" in job["result"]

    with aioresponses() as mocked:
        mocked.get(
            "https://discord.com/api/v10/users/@me",
            body="not json",
            status=200,
        )
        job = await _wait(manager2, await manager2.submit("check_discord_guild"))
    assert job["status"] == "failed"
    assert "invalid JSON" in job["result"]["error"]

    empty_settings = SimpleNamespace(**{**make_settings().__dict__, "discord_token": ""})
    manager_no_token = JobManager(_runtime(empty_settings, aiohttp_session))
    with caplog.at_level("DEBUG", logger="usherr.webui.jobs"):
        job = await _wait(manager_no_token, await manager_no_token.submit("test_discord"))
    assert job["status"] == "failed"
    assert job["result"]["ok"] is False
    assert job["result"]["invite_url"] is None
    assert "test-discord-token" not in caplog.text


async def test_test_wizarr_success_and_failure(aiohttp_session, settings) -> None:
    manager = JobManager(_runtime(settings, aiohttp_session))
    with aioresponses() as mocked:
        mocked.get(
            f"{settings.wizarr_url}/api/invitations",
            payload={"invitations": [{"id": 1}, {"id": 2}]},
            status=200,
        )
        job = await _wait(manager, await manager.submit("test_wizarr"))
    assert job["status"] == "done"
    assert job["result"] == {"ok": True, "invitation_count": 2}

    with aioresponses() as mocked:
        mocked.get(
            f"{settings.wizarr_url}/api/invitations",
            body="server error",
            status=500,
        )
        job = await _wait(manager, await manager.submit("test_wizarr"))
    assert job["status"] == "failed"
    assert job["result"]["ok"] is False
    assert "HTTP 500" in job["error"]


async def test_discover_wizarr_servers_and_libraries(aiohttp_session, settings) -> None:
    manager = JobManager(_runtime(settings, aiohttp_session))
    with aioresponses() as mocked:
        mocked.get(
            f"{settings.wizarr_url}/api/servers",
            payload={
                "servers": [
                    {"id": 1, "name": "Main"},
                    {"id": 2, "title": "Backup"},
                    {"server_id": 3},
                    "4",
                ]
            },
            status=200,
        )
        mocked.get(
            f"{settings.wizarr_url}/api/libraries",
            payload=[{"id": 10, "name": "Movies"}],
            status=200,
        )
        job = await _wait(manager, await manager.submit("discover_wizarr_servers"))
    assert job["status"] == "done"
    assert job["result"]["ok"] is True
    assert job["result"]["servers"] == [
        {"id": 1, "name": "Main"},
        {"id": 2, "name": "Backup"},
        {"id": 3, "name": "3"},
        {"id": "4", "name": "4"},
    ]
    assert job["result"]["libraries"] == [{"id": 10, "name": "Movies"}]

    with aioresponses() as mocked:
        mocked.get(
            f"{settings.wizarr_url}/api/servers",
            payload={"servers": []},
            status=200,
        )
        mocked.get(
            f"{settings.wizarr_url}/api/libraries",
            payload={"unexpected": {}},
            status=200,
        )
        job = await _wait(manager, await manager.submit("discover_wizarr_servers"))
    assert job["status"] == "done"
    assert job["result"]["libraries"] == []


async def test_discover_wizarr_requires_url_and_api_key(aiohttp_session, settings) -> None:
    missing_key = SimpleNamespace(**{**settings.__dict__, "wizarr_api_key": ""})
    manager = JobManager(_runtime(missing_key, aiohttp_session))
    job = await _wait(manager, await manager.submit("discover_wizarr_servers"))
    assert job["status"] == "failed"
    assert job["result"] == {
        "ok": False,
        "error": "Wizarr URL and API key must be configured and tested first.",
    }
    assert job["error"] == "Wizarr URL and API key must be configured and tested first."

    missing_url = SimpleNamespace(**{**settings.__dict__, "wizarr_url": ""})
    manager = JobManager(_runtime(missing_url, aiohttp_session))
    job = await _wait(manager, await manager.submit("discover_wizarr_servers"))
    assert job["status"] == "failed"
    assert job["result"]["ok"] is False
    assert "must be configured and tested first" in job["error"]


async def test_discover_wizarr_reports_auth_and_unexpected_errors(
    aiohttp_session, settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = JobManager(_runtime(settings, aiohttp_session))
    with aioresponses() as mocked:
        mocked.get(
            f"{settings.wizarr_url}/api/servers",
            body="401: Unauthorized",
            status=401,
        )
        job = await _wait(manager, await manager.submit("discover_wizarr_servers"))
    assert job["status"] == "failed"
    assert job["result"]["ok"] is False
    assert job["error"].startswith("Wizarr discovery failed:")
    assert "HTTP 401" in job["error"]
    assert job["error"] == job["result"]["error"]

    async def broken_http_json(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("unexpected boom")

    monkeypatch.setattr(jobs_module, "http_json", broken_http_json)
    job = await _wait(manager, await manager.submit("discover_wizarr_servers"))
    assert job["status"] == "failed"
    assert job["result"] == {"ok": False, "error": "Wizarr discovery failed: unexpected boom"}
    assert job["error"] == job["result"]["error"]


async def test_test_jellyfin_success_and_unexpected_response(aiohttp_session, settings) -> None:
    manager = JobManager(_runtime(settings, aiohttp_session))
    with aioresponses() as mocked:
        mocked.get(
            f"{settings.jellyfin_url}/Users",
            payload=[{"Name": "alice"}, {"Name": "bob"}],
            status=200,
        )
        job = await _wait(manager, await manager.submit("test_jellyfin"))
    assert job["status"] == "done"
    assert job["result"] == {"ok": True, "user_count": 2}

    with aioresponses() as mocked:
        mocked.get(
            f"{settings.jellyfin_url}/Users",
            payload={"Users": []},
            status=200,
        )
        job = await _wait(manager, await manager.submit("test_jellyfin"))
    assert job["status"] == "failed"
    assert "unexpected Jellyfin" in job["error"]


async def test_test_seerr_failure(aiohttp_session, settings) -> None:
    manager = JobManager(_runtime(settings, aiohttp_session))
    with aioresponses() as mocked:
        mocked.get(
            f"{settings.seerr_api_url}/user?take=1",
            body="forbidden",
            status=403,
        )
        job = await _wait(manager, await manager.submit("test_seerr"))
    assert job["status"] == "failed"
    assert job["result"]["ok"] is False


async def test_test_questorr_success_and_failure(
    aiohttp_session, settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeQuestorr:
        result: Any = [{"username": "a"}, {"username": "b"}]
        error: Exception | None = None

        def __init__(self, session: Any, passed_settings: Any) -> None:
            assert session is aiohttp_session
            assert passed_settings is settings

        async def seerr_users(self) -> list[dict[str, Any]]:
            if self.error is not None:
                raise self.error
            return self.result

    monkeypatch.setattr(jobs_module, "QuestorrClient", FakeQuestorr)
    manager = JobManager(_runtime(settings, aiohttp_session))
    job = await _wait(manager, await manager.submit("test_questorr"))
    assert job["result"] == {"ok": True, "user_count": 2}

    FakeQuestorr.error = RuntimeError("bad login")
    job = await _wait(manager, await manager.submit("test_questorr"))
    assert job["status"] == "failed"
    assert "RuntimeError" in job["error"]


async def test_test_webhook_resolves_name_and_id(aiohttp_session, settings) -> None:
    repo = FakeRepo()
    repo.rows[5] = {"id": 5, "name": "n8n-hook"}
    repo.by_name["n8n-hook"] = {"id": 5, "name": "n8n-hook"}
    webhooks = FakeWebhooks()
    manager = JobManager(_runtime(settings, aiohttp_session, repo=repo, webhooks=webhooks))

    job = await _wait(manager, await manager.submit("test_webhook", 5))
    assert job["status"] == "done"
    assert job["result"] == {"ok": True, "detail": "HTTP 200"}
    assert webhooks.calls == ["n8n-hook"]

    job = await _wait(manager, await manager.submit("test_webhook", "n8n-hook"))
    assert job["result"]["ok"] is True
    assert webhooks.calls == ["n8n-hook", "n8n-hook"]

    job = await _wait(manager, await manager.submit("test_webhook", "9"))
    assert webhooks.calls[-1] == "9"

    webhooks.result = (False, "connection refused")
    job = await _wait(manager, await manager.submit("test_webhook", "n8n-hook"))
    assert job["status"] == "failed"
    assert job["error"] == "connection refused"
    assert job["result"] == {"ok": False, "detail": "connection refused"}

    webhooks.error = RuntimeError("boom")
    job = await _wait(manager, await manager.submit("test_webhook", "n8n-hook"))
    assert job["status"] == "failed"
    assert "RuntimeError" in job["error"]

    job = await _wait(manager, await manager.submit("test_webhook", None))
    assert job["status"] == "failed"
    assert "target is required" in job["error"]


async def test_apply_encryption_success_failure_and_timeout(aiohttp_session, settings) -> None:
    store = FakeConfigStore(settings)
    manager = JobManager(_runtime(settings, aiohttp_session, store=store))
    job = await _wait(manager, await manager.submit("apply_encryption"))
    assert job["status"] == "done"
    assert job["result"] == {"ok": True, "encrypted_count": 3}
    assert store.enable_calls == 1

    store.raise_encryption = SecretKeyError("encryption key is not configured")
    job = await _wait(manager, await manager.submit("apply_encryption"))
    assert job["status"] == "failed"
    assert "encryption key is not configured" in job["error"]

    store.raise_encryption = None
    store.delay = 1.0
    fast_manager = JobManager(_runtime(settings, aiohttp_session, store=store), timeout=0.01)
    job = await _wait(fast_manager, await fast_manager.submit("apply_encryption"))
    assert job["status"] == "failed"
    assert "timed out" in job["error"]
    assert job["result"]["ok"] is False
    await fast_manager.shutdown()


async def test_job_checks_use_record_locale_and_default_english(
    aiohttp_session, make_settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_synthetic_job_catalog(monkeypatch)

    empty_token = SimpleNamespace(**{**make_settings().__dict__, "discord_token": ""})
    manager = JobManager(_runtime(empty_token, aiohttp_session))
    localized = await _wait(manager, await manager.submit("test_discord", locale=SYNTH_LOCALE))
    assert localized["result"]["error"] == "QAA-TOKEN-MISSING"
    assert localized["result"]["checks"] == [
        {"label": "QAA-TOKEN-LABEL", "ok": False, "detail": "QAA-TOKEN-MISSING"}
    ]
    english = await _wait(manager, await manager.submit("test_discord"))
    assert english["result"]["error"] == "Discord token is not configured"
    assert english["result"]["checks"] == [
        {
            "label": "Bot token",
            "ok": False,
            "detail": "Discord token is not configured",
        }
    ]

    manager_401 = JobManager(_runtime(make_settings(), aiohttp_session))
    with aioresponses() as mocked:
        mocked.get(
            "https://discord.com/api/v10/users/@me",
            body="401: Unauthorized",
            status=401,
        )
        rejected = await _wait(
            manager_401, await manager_401.submit("test_discord", locale=SYNTH_LOCALE)
        )
    assert rejected["result"]["error"] == "QAA-INVALID-TOKEN"
    assert rejected["result"]["checks"] == [
        {"label": "QAA-TOKEN-LABEL", "ok": False, "detail": "QAA-REJECTED"}
    ]

    missing_wizarr = SimpleNamespace(
        **{**make_settings().__dict__, "wizarr_url": "", "wizarr_api_key": ""}
    )
    manager_wizarr = JobManager(_runtime(missing_wizarr, aiohttp_session))
    localized_wizarr = await _wait(
        manager_wizarr,
        await manager_wizarr.submit("discover_wizarr_servers", locale=SYNTH_LOCALE),
    )
    assert localized_wizarr["result"]["error"] == "QAA-WIZARR-NOT-CONFIGURED"
    english_wizarr = await _wait(
        manager_wizarr, await manager_wizarr.submit("discover_wizarr_servers")
    )
    assert (
        english_wizarr["result"]["error"]
        == "Wizarr URL and API key must be configured and tested first."
    )


async def test_settings_refresh_failure_falls_back_to_runtime_snapshot(
    aiohttp_session, settings
) -> None:
    class BrokenStore(FakeConfigStore):
        async def get_settings(self) -> Any:
            raise RuntimeError("db broken")

    runtime = _runtime(settings, aiohttp_session, store=BrokenStore(settings))
    manager = JobManager(runtime)
    with aioresponses() as mocked:
        mocked.get(
            f"{settings.wizarr_url}/api/invitations",
            payload={"invitations": []},
            status=200,
        )
        job = await _wait(manager, await manager.submit("test_wizarr"))
    assert job["status"] == "done"
    assert job["result"] == {"ok": True, "invitation_count": 0}


async def test_shutdown_cancels_running_and_queued_tasks(aiohttp_session, settings) -> None:
    store = FakeConfigStore(settings)
    store.delay = 1.0
    manager = JobManager(_runtime(settings, aiohttp_session, store=store))
    job_id = await manager.submit("apply_encryption")
    await asyncio.sleep(0)
    await manager.shutdown()
    job = manager.get(job_id)
    assert job is not None
    assert job["status"] == "failed"
    assert job["error"] == "job cancelled"
