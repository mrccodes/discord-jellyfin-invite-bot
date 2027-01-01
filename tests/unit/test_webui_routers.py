from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from usherr import __version__
from usherr.config import ConfigError, Settings
from usherr.models import Event
from usherr.secrets import SecretStore
from usherr.settings_store import ConfigStore
from usherr.state import Repository
from usherr.webui.app import create_app
from usherr.webui.auth import SessionManager


class FakeJobs:
    def __init__(self) -> None:
        self.submitted: list[tuple[str, Any]] = []
        self.records: dict[str, dict[str, Any]] = {}

    async def submit(self, kind: str, target: Any = None) -> str:
        self.submitted.append((kind, target))
        job_id = f"job_{len(self.submitted)}"
        self.records[job_id] = {
            "id": job_id,
            "kind": kind,
            "status": "done",
            "progress": 100,
            "result": {"ok": True},
            "error": None,
        }
        return job_id

    def get(self, job_id: str) -> dict[str, Any] | None:
        return self.records.get(job_id)

    def list_jobs(self) -> list[dict[str, Any]]:
        return list(self.records.values())


class FakeWebhooks:
    def __init__(self) -> None:
        self.drain_calls = 0

    async def drain_outbox(self) -> int:
        self.drain_calls += 1
        return 0


class FakeRuntime:
    def __init__(
        self,
        repo: Repository,
        store: ConfigStore,
        secrets: SecretStore,
        bootstrap: Settings,
        *,
        jobs: Any = None,
        webhooks: Any = None,
        static_dir: Path | None = None,
    ) -> None:
        self.bootstrap = bootstrap
        self.settings = bootstrap
        self.repo = repo
        self.config_store = store
        self.secrets = secrets
        self.session_manager = SessionManager(b"router-test-secret", repo)
        self.jobs = jobs or FakeJobs()
        self.webhooks = webhooks or FakeWebhooks()
        self.bot_state = "stopped"
        self.bot_running = False
        self.bot_error: str | None = None
        self.reload_calls = 0
        self.reload_webhooks_calls = 0
        self.restart_calls = 0
        self.static_dir = static_dir

    async def reload_settings(self) -> None:
        self.reload_calls += 1
        if await self.is_setup_complete():
            self.bot_state = "starting"
        else:
            self.bot_state = "incomplete"

    async def reload_webhooks(self) -> None:
        self.reload_webhooks_calls += 1

    async def restart_bot(self) -> None:
        self.restart_calls += 1
        self.bot_state = "running"
        self.bot_running = True

    async def is_setup_complete(self) -> bool:
        return bool(await self.config_store.get_internal("webui.setup_complete", False))


async def _make_runtime(
    repo: Repository,
    env: dict[str, str] | None = None,
    *,
    key: str | None = None,
    jobs: Any = None,
    webhooks: Any = None,
    static_dir: Path | None = None,
) -> FakeRuntime:
    secrets = SecretStore(key)
    env_copy = dict(env or {})
    if key:
        env_copy["USHERR_ENCRYPTION_KEY"] = key
    store = ConfigStore(repo, secrets, env=env_copy)
    settings: Settings | None = None
    try:
        settings = await store.initialize()
    except ConfigError:
        settings = None
    bootstrap = Settings(
        data_dir=repo.path.parent,
        encryption_key=key,
        web_ui_port=8701,
    )
    runtime = FakeRuntime(
        repo,
        store,
        secrets,
        settings or bootstrap,
        jobs=jobs,
        webhooks=webhooks,
        static_dir=static_dir,
    )
    return runtime


def _client(runtime: FakeRuntime) -> TestClient:
    return TestClient(create_app(runtime))


def _session(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/session")
    assert response.status_code == 200, response.text
    return response.json()


def _csrf(client: TestClient) -> str:
    return str(_session(client)["csrf_token"])


def _webhook_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "hook-one",
        "enabled": True,
        "url": "https://hooks.test/endpoint",
        "method": "POST",
        "events": ["user.mapped"],
        "headers": {},
        "timeout_seconds": 20,
        "retries": 5,
        "gate": False,
        "gate_failure": "block",
        "payload": None,
    }
    payload.update(overrides)
    return payload


async def test_session_endpoint_cookie_csrf_and_sliding_refresh(
    repository: Repository,
) -> None:
    runtime = await _make_runtime(repository)
    client = _client(runtime)
    response = client.get("/api/session")
    assert response.status_code == 200
    body = response.json()
    assert body["authenticated"] is True
    assert body["csrf_token"]
    assert body["setup_complete"] is False
    assert body["expires_at"]
    assert "set-cookie" in response.headers

    response2 = client.get("/api/settings")
    assert response2.status_code == 200
    assert "set-cookie" in response2.headers


async def test_csrf_and_auth_rejections(repository: Repository) -> None:
    runtime = await _make_runtime(repository)
    client = _client(runtime)
    _session(client)
    # Missing CSRF header.
    response = client.post("/api/setup/draft", json={"step": 1, "values": {}})
    assert response.status_code == 403
    response = client.post(
        "/api/setup/draft",
        json={"step": 1, "values": {}},
        headers={"X-CSRF-Token": "wrong"},
    )
    assert response.status_code == 403
    # No session cookie at all -> 401.
    fresh = _client(runtime)
    response = fresh.post(
        "/api/setup/draft",
        json={"step": 1, "values": {}},
        headers={"X-CSRF-Token": "anything"},
    )
    assert response.status_code == 401


async def test_passcode_set_verify_lock_and_logout(repository: Repository) -> None:
    runtime = await _make_runtime(repository)
    owner = _client(runtime)
    session = _session(owner)
    csrf = session["csrf_token"]
    headers = {"X-CSRF-Token": csrf}

    assert (
        owner.post(
            "/api/session/passcode",
            json={"passcode": "   "},
            headers=headers,
        ).status_code
        == 422
    )
    response = owner.post(
        "/api/session/passcode",
        json={"passcode": "unlock-me"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["authenticated"] is True

    # A new browser session is locked and cannot read settings.
    stranger = _client(runtime)
    locked = _session(stranger)
    assert locked["authenticated"] is False
    assert locked["csrf_token"]
    assert stranger.get("/api/settings").status_code == 401
    assert stranger.get("/api/settings/export").status_code == 401

    wrong = stranger.post(
        "/api/session/passcode",
        json={"passcode": "nope"},
        headers={"X-CSRF-Token": locked["csrf_token"]},
    )
    assert wrong.status_code == 401
    # Exempt from CSRF while verifying.
    unlocked = stranger.post("/api/session/passcode", json={"passcode": "unlock-me"})
    assert unlocked.status_code == 200
    assert unlocked.json()["authenticated"] is True
    assert stranger.get("/api/settings").status_code == 200

    # Changing the passcode while authenticated requires CSRF.
    new_csrf = unlocked.json()["csrf_token"]
    assert stranger.post("/api/session/passcode", json={"passcode": "new-pass"}).status_code == 403
    changed = stranger.post(
        "/api/session/passcode",
        json={"passcode": "new-pass"},
        headers={"X-CSRF-Token": new_csrf},
    )
    assert changed.status_code == 200
    assert changed.json()["authenticated"] is True

    # Logout clears the session and requires CSRF.
    logout_csrf = changed.json()["csrf_token"]
    assert stranger.post("/api/session/logout").status_code == 403
    assert (
        stranger.post(
            "/api/session/logout",
            headers={"X-CSRF-Token": logout_csrf},
        ).status_code
        == 200
    )
    after_logout = _session(stranger)
    assert after_logout["authenticated"] is False


async def test_setup_state_draft_autosave_and_validation(
    repository: Repository,
) -> None:
    runtime = await _make_runtime(repository)
    client = _client(runtime)
    csrf = _csrf(client)
    headers = {"X-CSRF-Token": csrf}

    state = client.get("/api/setup/state")
    assert state.status_code == 200
    body = state.json()
    assert body["step"] == 1
    assert body["completed_steps"] == []
    assert body["draft"] == {}
    assert body["encryption_status"]["enabled"] is False
    assert "seeding_summary" in body
    assert isinstance(body["checks"], list)
    assert any(check["name"] == "configuration" for check in body["checks"])

    draft_response = client.post(
        "/api/setup/draft",
        json={
            "step": 2,
            "values": {
                "discord.token": "draft-token",
                "discord.guild_id": "12345",
                "wizarr.url": "http://wizarr.local:5690",
                "wizarr.server_ids": "1, 2",
            },
        },
        headers=headers,
    )
    assert draft_response.status_code == 200, draft_response.text
    draft_body = draft_response.json()
    assert draft_body["ok"] is True
    assert draft_body["step"] == 2
    assert draft_body["completed_steps"] == [1]
    assert "discord.token" in draft_body["saved_keys"]

    state2 = client.get("/api/setup/state").json()
    assert state2["step"] == 2
    assert state2["completed_steps"] == [1]
    # Secrets never round-trip in the drafts response.
    assert "discord.token" not in state2["draft"]
    assert state2["draft"]["discord.guild_id"] == "12345"
    assert state2["draft"]["wizarr.url"] == "http://wizarr.local:5690"
    row = await repository.get_setting("discord.token")
    assert row is not None
    assert json.loads(row["value"]) == "draft-token"
    assert row["source"] == "ui"

    # Blank secret drafts keep the stored secret.
    response = client.post(
        "/api/setup/draft",
        json={"step": 2, "values": {"discord.token": ""}},
        headers=headers,
    )
    assert response.status_code == 200
    assert json.loads((await repository.get_setting("discord.token"))["value"]) == "draft-token"

    # Invalid value is rejected atomically with field errors.
    before = await repository.get_setting("wizarr.url")
    invalid = client.post(
        "/api/setup/draft",
        json={"step": 2, "values": {"wizarr.url": "ftp://bad"}},
        headers=headers,
    )
    assert invalid.status_code == 422
    invalid_body = invalid.json()
    assert "wizarr.url" in invalid_body["detail"]
    assert any("wizarr.url" in error for error in invalid_body["errors"])
    assert await repository.get_setting("wizarr.url") == before

    # Finish is blocked until required settings exist.
    finish = client.post("/api/setup/finish", headers=headers)
    assert finish.status_code == 422
    assert finish.json()["errors"]


async def test_setup_state_hydrates_db_and_draft_only_updates_present_keys(
    repository: Repository, base_env: dict[str, str]
) -> None:
    runtime = await _make_runtime(repository, base_env)
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}

    state = client.get("/api/setup/state").json()
    assert "discord.token" not in state["draft"]
    assert state["draft"]["discord.guild_id"] == 111111111111111111
    assert state["draft"]["wizarr.server_ids"] == [1, 2]
    assert state["configured_secrets"]
    assert set(state["configured_secrets"]) == {
        "discord.token",
        "wizarr.api_key",
        "jellyfin.api_key",
        "seerr.api_key",
        "questorr.password",
    }
    assert state["masked_secrets"]["discord.token"] == "••••oken"
    assert state["sources"]["discord.guild_id"] == "env"
    assert state["sources"]["discord.token"] == "env"
    assert state["sources"]["discord.member_role_id"] == "default"
    rows_before = await repository.get_settings_map()

    # Echoing an untouched seeded value preserves env provenance and does not
    # create rows for keys that were not sent.
    echo = client.post(
        "/api/setup/draft",
        json={
            "step": 2,
            "values": {
                "discord.guild_id": "111111111111111111",
                "discord.member_role_id": "999",
            },
        },
        headers=headers,
    )
    assert echo.status_code == 200, echo.text
    assert echo.json()["saved_keys"] == ["discord.guild_id", "discord.member_role_id"]
    rows_after = await repository.get_settings_map()
    assert rows_after["discord.guild_id"]["source"] == "env"
    assert rows_after["discord.member_role_id"]["source"] == "ui"
    added_rows = {key for key in set(rows_after) - set(rows_before) if not key.startswith("webui.")}
    assert added_rows == {"discord.member_role_id"}
    state2 = client.get("/api/setup/state").json()
    assert state2["sources"]["discord.guild_id"] == "env"
    assert state2["sources"]["discord.member_role_id"] == "ui"
    assert state2["draft"]["discord.member_role_id"] == "999"

    # Blank secret values are ignored and never overwrite configured secrets.
    blank = client.post(
        "/api/setup/draft",
        json={"step": 2, "values": {"discord.token": "   "}},
        headers=headers,
    )
    assert blank.status_code == 200
    assert blank.json()["saved_keys"] == []
    row = await repository.get_setting("discord.token")
    assert row is not None and json.loads(row["value"]) == "test-discord-token"

    # Validation failures return 422 with detail and errors and change nothing.
    before_invalid = await repository.get_settings_map()
    invalid = client.post(
        "/api/setup/draft",
        json={"step": 2, "values": {"discord.guild_id": "not-an-int"}},
        headers=headers,
    )
    assert invalid.status_code == 422
    body = invalid.json()
    assert "discord.guild_id" in body["detail"]
    assert body["errors"]
    assert await repository.get_settings_map() == before_invalid


async def test_retry_schedules_drain_without_outbound_io_before_response(
    repository: Repository, base_env: dict[str, str]
) -> None:
    class BlockingWebhooks:
        def __init__(self) -> None:
            self.release = asyncio.Event()
            self.outbound_calls = 0

        async def drain_outbox(self) -> int:
            await self.release.wait()
            self.outbound_calls += 1
            return 1

    webhooks = BlockingWebhooks()
    runtime = await _make_runtime(repository, base_env, webhooks=webhooks)
    event = Event(
        id="evt_retry_async",
        type="user.mapped",
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        data={"discord": {"id": "1"}},
    )
    await repository.insert_event(event)
    delivery_id = await repository.enqueue_delivery(
        event_id=event.id,
        hook_name="hook-one",
        url="https://hooks.test/endpoint",
        method="POST",
        headers_json={},
        body="{}",
        max_attempts=1,
        next_attempt_at=None,
        status="failed",
    )
    app = create_app(runtime)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = (await client.get("/api/session")).json()["csrf_token"]
        response = await asyncio.wait_for(
            client.post(
                f"/api/webhooks/deliveries/{delivery_id}/retry",
                headers={"X-CSRF-Token": csrf},
            ),
            timeout=1.0,
        )
        assert response.status_code == 200
        assert response.json() == {"ok": True, "queued": True}
        assert webhooks.outbound_calls == 0
        pending = await repository.list_pending_deliveries()
        assert [row["id"] for row in pending] == [delivery_id]
        webhooks.release.set()
        for _ in range(100):
            if webhooks.outbound_calls:
                break
            await asyncio.sleep(0.01)
        assert webhooks.outbound_calls == 1


async def test_setup_finish_starts_bot_and_clears_draft(
    repository: Repository, base_env: dict[str, str]
) -> None:
    runtime = await _make_runtime(repository, base_env)
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}
    client.post(
        "/api/setup/draft",
        json={"step": 7, "values": {"wizarr.public_url": "https://join.new.test"}},
        headers=headers,
    )
    assert await runtime.config_store.get_internal("webui.setup_draft", {}) != {}

    finish = client.post("/api/setup/finish", headers=headers)
    assert finish.status_code == 200, finish.text
    body = finish.json()
    assert body["ok"] is True
    assert body["setup_complete"] is True
    assert body["bot_state"] == "starting"
    assert runtime.reload_calls == 1
    assert await runtime.config_store.get_internal("webui.setup_complete") is True
    assert await runtime.config_store.get_internal("webui.setup_draft", None) is None

    state = client.get("/api/setup/state").json()
    assert "discord.token" not in state["draft"]
    assert state["draft"]["wizarr.public_url"] == "https://join.new.test"
    assert "discord.token" in state["configured_secrets"]
    assert state["sources"]["discord.token"] == "env"
    assert state["checks"][0]["ok"] is True


async def test_setup_finish_bot_startup_failure_clears_setup_complete(
    repository: Repository, base_env: dict[str, str]
) -> None:
    runtime = await _make_runtime(repository, base_env)
    wait_calls = 0

    async def failing_wait() -> None:
        nonlocal wait_calls
        wait_calls += 1
        runtime.bot_state = "error"
        runtime.bot_error = (
            "Discord rejected slash-command sync (403 / 50001 Missing Access): re-invite "
            "with both `bot` and `applications.commands` scopes."
        )

    runtime.wait_for_bot_start = failing_wait  # type: ignore[attr-defined]
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}
    finish = client.post("/api/setup/finish", headers=headers)
    assert finish.status_code == 422, finish.text
    body = finish.json()
    assert "ok" not in body
    assert "50001 Missing Access" in body["detail"]
    assert body["errors"] == [body["detail"]]
    assert body["bot_state"] == "error"
    assert body["bot_error"] == runtime.bot_error
    assert wait_calls == 1
    assert await runtime.config_store.get_internal("webui.setup_complete", False) is False
    state = client.get("/api/setup/state").json()
    assert state["draft"]["discord.guild_id"] == 111111111111111111


async def test_setup_finish_success_waits_for_bot_start(
    repository: Repository, base_env: dict[str, str]
) -> None:
    runtime = await _make_runtime(repository, base_env)
    wait_calls = 0

    async def successful_wait() -> None:
        nonlocal wait_calls
        wait_calls += 1
        runtime.bot_state = "running"

    runtime.wait_for_bot_start = successful_wait  # type: ignore[attr-defined]
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}
    finish = client.post("/api/setup/finish", headers=headers)
    assert finish.status_code == 200, finish.text
    body = finish.json()
    assert body == {"ok": True, "setup_complete": True, "bot_state": "running"}
    assert wait_calls == 1
    assert await runtime.config_store.get_internal("webui.setup_complete") is True


async def test_settings_grouped_view_update_bulk_and_errors(
    repository: Repository, base_env: dict[str, str]
) -> None:
    runtime = await _make_runtime(repository, base_env)
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}

    response = client.get("/api/settings")
    assert response.status_code == 200
    body = response.json()
    assert "discord" in body["groups"]
    entries = {entry["key"]: entry for group in body["groups"].values() for entry in group}
    token_entry = entries["discord.token"]
    assert token_entry["type"] == "secret"
    assert token_entry["value"] == "••••oken"
    assert token_entry["masked"] == "••••oken"
    assert token_entry["configured"] is True
    assert token_entry["required"] is True
    assert token_entry["source"] == "env"
    assert entries["wizarr.server_ids"]["type"] == "int_list"
    assert entries["wizarr.server_ids"]["value"] == [1, 2]
    assert entries["wizarr.server_ids"]["masked"] == ""
    assert body["encryption_status"]["plaintext_secrets"] == 5
    assert "DISCORD_TOKEN" in body["seeding_summary"]["env_seeded"]

    update = client.put(
        "/api/settings/discord.admin_channel_id",
        json={"value": "98765"},
        headers=headers,
    )
    assert update.status_code == 200, update.text
    row = await repository.get_setting("discord.admin_channel_id")
    assert row is not None and row["source"] == "ui"
    assert runtime.reload_calls == 1

    invalid = client.put(
        "/api/settings/wizarr.url",
        json={"value": "not-a-url"},
        headers=headers,
    )
    assert invalid.status_code == 422
    assert "wizarr.url" in invalid.json()["detail"]
    assert runtime.reload_calls == 1

    invalid_type = client.put(
        "/api/settings/discord.guild_id",
        json={"value": "not-an-integer"},
        headers=headers,
    )
    assert invalid_type.status_code == 422
    assert "discord.guild_id" in invalid_type.json()["detail"]
    assert runtime.reload_calls == 1

    unknown = client.put(
        "/api/settings/not.a.key",
        json={"value": "x"},
        headers=headers,
    )
    assert unknown.status_code == 404
    bootstrap_only = client.put(
        "/api/settings/security.encryption_key",
        json={"value": "x"},
        headers=headers,
    )
    assert bootstrap_only.status_code == 404

    bulk = client.post(
        "/api/settings/bulk",
        json={
            "values": {
                "onboarding.auto_invite": False,
                "roles.watch_role_ids": "1, 2",
            }
        },
        headers=headers,
    )
    assert bulk.status_code == 200
    assert bulk.json()["keys"] == ["onboarding.auto_invite", "roles.watch_role_ids"]
    assert runtime.reload_calls == 2

    bad_bulk = client.post(
        "/api/settings/bulk",
        json={"values": {"onboarding.auto_invite": "maybe"}},
        headers=headers,
    )
    assert bad_bulk.status_code == 422
    assert bad_bulk.json()["errors"]


async def test_settings_encryption_apply_reveal_and_export(
    repository: Repository,
    base_env: dict[str, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    key = "K" * 32
    runtime = await _make_runtime(repository, base_env, key=key)
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}

    apply = client.post("/api/settings/encryption/apply", headers=headers)
    assert apply.status_code == 200
    assert apply.json()["job_id"].startswith("job_")
    assert runtime.jobs.submitted == [("apply_encryption", None)]

    with caplog.at_level(logging.INFO, logger="usherr.webui.settings"):
        reveal = client.get("/api/settings/discord.token/reveal")
    assert reveal.status_code == 200
    assert reveal.json() == {"key": "discord.token", "value": "test-discord-token"}
    assert "revealed secret setting 'discord.token'" in caplog.text
    assert "test-discord-token" not in caplog.text

    non_secret = client.get("/api/settings/wizarr.url/reveal")
    assert non_secret.status_code == 404

    redacted = client.get("/api/settings/export?include_secrets=false")
    assert redacted.status_code == 200
    redacted_body = redacted.json()
    assert redacted_body["format"] == "usherr-config"
    assert redacted_body["include_secrets"] is False
    assert redacted_body["settings"]["discord.token"] == "••••oken"
    assert "test-discord-token" not in json.dumps(redacted_body)
    assert redacted_body["settings"]["wizarr.url"] == "http://wizarr.local:5690"
    assert redacted_body["settings"]["security.encryption_key"] == "••••" + key[-4:]

    with caplog.at_level(logging.INFO, logger="usherr.webui.settings"):
        full = client.get("/api/settings/export?include_secrets=true")
    assert full.status_code == 200
    full_body = full.json()
    assert full_body["include_secrets"] is True
    assert full_body["settings"]["discord.token"] == "test-discord-token"
    assert full_body["settings"]["security.encryption_key"] == key
    assert "exported configuration including secrets" in caplog.text
    assert "test-discord-token" not in caplog.text


async def test_webhooks_crud_masking_and_encryption(
    repository: Repository, base_env: dict[str, str]
) -> None:
    runtime = await _make_runtime(repository, base_env)
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}

    payload = _webhook_payload(
        headers={"Authorization": "Bearer topsecret", "X-Trace": "abc"},
        secret="signing-secret",
        events=["user.mapped", "*"],
        timeout_seconds=15,
        retries=2,
        gate=True,
        gate_failure="continue",
        payload={"event": "${event.type}"},
    )
    created = client.post("/api/webhooks", json=payload, headers=headers)
    assert created.status_code == 201, created.text
    hook = created.json()
    assert hook["name"] == "hook-one"
    assert hook["enabled"] is True
    assert hook["events"] == ["user.mapped", "*"]
    assert hook["headers"]["Authorization"] == "••••cret"
    assert hook["headers"]["X-Trace"] == "abc"
    assert hook["secret_configured"] is True
    assert hook["secret_masked"] == "••••cret"
    assert hook["secret"] == "••••cret"
    assert hook["timeout_seconds"] == 15
    assert hook["retries"] == 2
    assert hook["gate"] is True
    assert hook["gate_failure"] == "continue"
    assert hook["payload"] == {"event": "${event.type}"}
    hook_id = hook["id"]
    assert runtime.reload_webhooks_calls == 1

    listing = client.get("/api/webhooks")
    assert listing.status_code == 200
    assert isinstance(listing.json(), list)
    assert len(listing.json()) == 1
    assert listing.json()[0]["secret"] == "••••cret"
    assert "topsecret" not in json.dumps(listing.json())

    # Editing with masked header and blank secret preserves stored values.
    update_payload = _webhook_payload(
        name="hook-one",
        url="https://hooks.test/endpoint-v2",
        headers={"Authorization": "••••cret", "X-Trace": "changed"},
    )
    updated = client.put(f"/api/webhooks/{hook_id}", json=update_payload, headers=headers)
    assert updated.status_code == 200, updated.text
    updated_body = updated.json()
    assert updated_body["url"] == "https://hooks.test/endpoint-v2"
    assert updated_body["headers"]["Authorization"] == "••••cret"
    assert updated_body["headers"]["X-Trace"] == "changed"
    assert updated_body["secret_configured"] is True
    assert updated_body["secret_masked"] == "••••cret"
    assert runtime.reload_webhooks_calls == 2

    row = await repository.get_webhook(hook_id)
    assert row is not None
    stored_headers = json.loads(row["headers"])
    assert stored_headers["Authorization"] == "Bearer topsecret"
    assert stored_headers["X-Trace"] == "changed"
    assert row["secret"] == "signing-secret"

    second = client.post(
        "/api/webhooks",
        json=_webhook_payload(name="hook-two"),
        headers=headers,
    )
    assert second.status_code == 201
    duplicate = client.put(
        f"/api/webhooks/{hook_id}",
        json=_webhook_payload(name="hook-two"),
        headers=headers,
    )
    assert duplicate.status_code == 422
    duplicate_create = client.post(
        "/api/webhooks",
        json=_webhook_payload(name="hook-one"),
        headers=headers,
    )
    assert duplicate_create.status_code == 422

    assert client.delete(f"/api/webhooks/{hook_id}", headers=headers).status_code == 200
    assert client.delete(f"/api/webhooks/{hook_id}", headers=headers).status_code == 404
    assert (
        client.put("/api/webhooks/999", json=_webhook_payload(), headers=headers).status_code == 404
    )


async def test_webhooks_encrypted_storage_and_validation(
    repository: Repository, base_env: dict[str, str]
) -> None:
    key = "E" * 32
    runtime = await _make_runtime(repository, base_env, key=key)
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}
    payload = _webhook_payload(
        headers={"Authorization": "Bearer topsecret"},
        secret="signing-secret",
    )
    created = client.post("/api/webhooks", json=payload, headers=headers)
    assert created.status_code == 201
    row = await repository.get_webhook(created.json()["id"])
    assert row is not None
    assert row["secret"].startswith("v1:")
    stored_headers = json.loads(row["headers"])
    assert stored_headers["Authorization"]["__encrypted__"].startswith("v1:")
    assert "topsecret" not in row["secret"]
    assert "topsecret" not in row["headers"]

    validations = [
        {"name": "bad name"},
        {"name": ""},
        {"url": ""},
        {"url": "ftp://hooks.test"},
        {"url": "http://${BAD"},
        {"method": "DELETE"},
        {"events": []},
        {"events": ["not.an.event"]},
        {"gate_failure": "explode"},
        {"timeout_seconds": -1},
        {"retries": -1},
        {"payload": "${bad path}"},
        {"headers": {"": "value"}},
        {"headers": {"X-Test": "${BAD"}},
        {"headers": {"X-Test": "bad\nvalue"}},
    ]
    for index, override in enumerate(validations):
        body = _webhook_payload()
        if "name" not in override:
            body["name"] = f"invalid-{index}"
        body.update(override)
        response = client.post("/api/webhooks", json=body, headers=headers)
        assert response.status_code == 422, (override, response.text)
        assert response.json()["errors"]
    assert len(await repository.list_webhooks()) == 1

    # Environment reference headers and URLs are stored verbatim, not expanded.
    env_ref = client.post(
        "/api/webhooks",
        json=_webhook_payload(
            name="env-hook",
            url="https://${HOOK_HOST}/hook",
            headers={"Authorization": "${N8N_AUTH}"},
        ),
        headers=headers,
    )
    assert env_ref.status_code == 201
    env_row = await repository.get_webhook(env_ref.json()["id"])
    assert env_row is not None
    assert json.loads(env_row["headers"])["Authorization"] == "${N8N_AUTH}"
    assert env_ref.json()["headers"]["Authorization"] == "${N8N_AUTH}"


async def test_webhook_test_endpoint_and_deliveries_history(
    repository: Repository, base_env: dict[str, str]
) -> None:
    runtime = await _make_runtime(repository, base_env)
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}

    created = client.post("/api/webhooks", json=_webhook_payload(), headers=headers)
    assert created.status_code == 201
    hook_id = created.json()["id"]

    test_response = client.post(f"/api/webhooks/{hook_id}/test", headers=headers)
    assert test_response.status_code == 200
    assert test_response.json()["id"] == test_response.json()["job_id"]
    assert test_response.json()["webhook_id"] == hook_id
    assert test_response.json()["job_id"].startswith("job_")
    assert runtime.jobs.submitted == [("test_webhook", "hook-one")]
    assert client.post("/api/webhooks/999/test", headers=headers).status_code == 404

    event = Event(
        id="evt_history_1",
        type="user.mapped",
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        data={"discord": {"id": "123"}},
    )
    await repository.insert_event(event)
    delivery_id = await repository.enqueue_delivery(
        event_id=event.id,
        hook_name="hook-one",
        url="https://hooks.test/endpoint",
        method="POST",
        headers_json={
            "Authorization": "Bearer topsecret",
            "X-Trace": "ok",
            "X-Template": "${ENV_TOKEN}",
            "X-Cipher": "v1:nonce:cipher",
        },
        body="{}",
        max_attempts=3,
        next_attempt_at=event.created_at,
        status="failed",
    )

    deliveries = client.get("/api/webhooks/deliveries")
    assert deliveries.status_code == 200
    records = deliveries.json()
    assert isinstance(records, list)
    assert len(records) == 1
    record = records[0]
    assert record["id"] == delivery_id
    assert record["event_type"] == "user.mapped"
    assert record["headers"]["Authorization"] == "••••cret"
    assert record["headers"]["X-Trace"] == "ok"
    assert record["headers"]["X-Template"] == "••••"
    assert record["headers"]["X-Cipher"] == "••••"
    assert record["status"] == "failed"

    retry = client.post(f"/api/webhooks/deliveries/{delivery_id}/retry", headers=headers)
    assert retry.status_code == 200
    assert retry.json() == {"ok": True, "queued": True}
    for _ in range(100):
        if runtime.webhooks.drain_calls:
            break
        await asyncio.sleep(0.01)
    assert runtime.webhooks.drain_calls == 1
    pending = await repository.list_pending_deliveries()
    assert [row["id"] for row in pending] == [delivery_id]
    assert pending[0]["attempts"] == 0
    assert pending[0]["last_error"] is None
    assert pending[0]["next_attempt_at"]

    missing = client.post("/api/webhooks/deliveries/999/retry", headers=headers)
    assert missing.status_code == 404


async def test_jobs_endpoints(repository: Repository) -> None:
    runtime = await _make_runtime(repository)
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}

    assert client.post("/api/jobs", json={"kind": "bogus"}, headers=headers).status_code == 422
    created = client.post(
        "/api/jobs", json={"kind": "test_wizarr", "target": None}, headers=headers
    )
    assert created.status_code == 200
    job_id = created.json()["id"]
    fetched = client.get(f"/api/jobs/{job_id}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == job_id
    assert fetched.json()["status"] == "done"
    assert fetched.json()["result"] == {"ok": True}
    assert client.get("/api/jobs/missing").status_code == 404
    listing = client.get("/api/jobs")
    assert listing.status_code == 200
    assert listing.json()[0]["id"] == job_id


async def test_system_status_counts_events_restart_and_logs(
    repository: Repository,
    base_env: dict[str, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    runtime = await _make_runtime(repository, base_env)
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}

    await repository.upsert_user(discord_user_id="1", status="mapped")
    await repository.create_invitation(discord_user_id="2", status="pending")
    await repository.upsert_active_suspension(
        discord_user_id="3", ends_at="2030-01-01T00:00:00+00:00"
    )
    await repository.upsert_active_guestpass(
        discord_user_id="4", duration_seconds=60, status="pending_redemption"
    )
    await repository.add_blocklist("5", "spammer", "reason", "admin", "2026-01-01")
    runtime.bot_state = "running"
    runtime.bot_running = True
    runtime.bot_error = "previous startup failure"
    event = Event(
        id="evt_status_1",
        type="user.mapped",
        created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        data={"discord": {"id": "1"}, "note": "hello"},
    )
    await repository.insert_event(event)
    await repository.enqueue_delivery(
        event_id=event.id,
        hook_name="hook-one",
        url="https://hooks.test/endpoint",
        method="POST",
        headers_json={},
        body="{}",
        max_attempts=1,
        next_attempt_at=None,
        status="pending",
    )

    response = client.get("/api/system/status")
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == __version__
    assert body["setup_complete"] is False
    assert body["bot_running"] is True
    assert body["bot_state"] == "running"
    assert body["bot_error"] == "previous startup failure"
    assert body["web_ui_port"] == 8701
    assert body["encryption"]["enabled"] is False
    assert body["counts"] == {
        "users": 1,
        "pending_invites": 1,
        "active_suspensions": 1,
        "active_guestpasses": 1,
        "blocklisted": 1,
        "webhooks": 0,
        "outbox_pending": 1,
        "outbox_delivered": 0,
        "outbox_failed": 0,
    }
    assert body["last_events"][0]["type"] == "user.mapped"
    assert body["last_events"][0]["data"]["note"] == "hello"

    restart = client.post("/api/system/bot/restart", headers=headers)
    assert restart.status_code == 200
    assert restart.json() == {"ok": True, "bot_state": "running"}
    assert runtime.restart_calls == 1

    logging.getLogger("usherr.test").warning("hello-log-line")
    logs = client.get("/api/system/logs?lines=5")
    assert logs.status_code == 200
    assert any("hello-log-line" in line for line in logs.json()["lines"])
    assert client.get("/api/system/logs?lines=0").status_code == 422
    assert client.get("/api/system/logs?lines=9999").status_code == 422


async def test_system_restart_reports_incomplete_state(repository: Repository) -> None:
    runtime = await _make_runtime(repository)

    async def fake_restart() -> None:
        runtime.bot_state = "incomplete"
        runtime.bot_running = False

    runtime.restart_bot = fake_restart  # type: ignore[method-assign]
    client = _client(runtime)
    headers = {"X-CSRF-Token": _csrf(client)}
    response = client.post("/api/system/bot/restart", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"ok": False, "bot_state": "incomplete"}


async def test_docs_index_content_and_traversal(
    repository: Repository,
) -> None:
    runtime = await _make_runtime(repository)
    client = _client(runtime)
    _session(client)

    index = client.get("/api/docs")
    assert index.status_code == 200
    entries = index.json()
    assert isinstance(entries, list)
    slugs = [entry["slug"] for entry in entries]
    assert "index" in slugs and "commands" in slugs and "webhooks" in slugs
    assert slugs[0] == "index"
    assert all(entry["title"] and entry["section"] for entry in entries)

    doc = client.get("/api/docs/commands")
    assert doc.status_code == 200
    body = doc.json()
    assert body["title"] == "Command reference"
    assert body["markdown"].startswith("# Command reference")

    doc_md = client.get("/api/docs/index.md")
    assert doc_md.status_code == 200
    assert doc_md.json()["title"] == "Welcome to usherr"

    for bad_slug in ("missing", "..%2F..%2Fsecret", "bad$slug", ".."):
        response = client.get(f"/api/docs/{bad_slug}")
        assert response.status_code == 404, (bad_slug, response.status_code)


async def test_spa_fallback_and_static_serving(repository: Repository, tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html>usherr SPA</html>", encoding="utf-8")
    assets = static_dir / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("console.log('app')", encoding="utf-8")

    runtime = await _make_runtime(repository, static_dir=static_dir)
    client = _client(runtime)
    root = client.get("/")
    assert root.status_code == 200
    assert "usherr SPA" in root.text
    spa_route = client.get("/setup")
    assert spa_route.status_code == 200
    assert "usherr SPA" in spa_route.text
    asset = client.get("/assets/app.js")
    assert asset.status_code == 200
    assert "console.log" in asset.text
    assert client.get("/api/unknown").status_code == 404
    assert client.get("/api").status_code == 404

    # Without static assets the fallback HTML links to /api/docs.
    plain_runtime = await _make_runtime(repository, static_dir=tmp_path / "missing-static")
    plain_client = _client(plain_runtime)
    fallback = plain_client.get("/")
    assert fallback.status_code == 200
    assert "/api/docs" in fallback.text


async def test_request_validation_errors_are_json_with_detail(
    repository: Repository,
) -> None:
    runtime = await _make_runtime(repository)
    client = _client(runtime)
    response = client.post(
        "/api/setup/draft",
        json={"step": "not-an-int", "values": {}},
        headers={"X-CSRF-Token": _csrf(client)},
    )
    assert response.status_code == 422
    body = response.json()
    assert isinstance(body["detail"], str)
    assert body["errors"]


async def test_settings_runtime_without_config_store_error(
    repository: Repository,
) -> None:
    runtime = await _make_runtime(repository)
    runtime.config_store = None
    client = TestClient(create_app(runtime), raise_server_exceptions=False)
    response = client.get("/api/settings")
    assert response.status_code == 500
    # Session manager still works for auth paths.
    assert client.get("/api/session").status_code == 200
