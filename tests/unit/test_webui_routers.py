from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import usherr.i18n as i18n_module
from usherr import __version__
from usherr.config import ConfigError, Settings
from usherr.models import Event
from usherr.secrets import SecretStore
from usherr.settings_store import ConfigStore
from usherr.state import Repository
from usherr.webui.app import create_app
from usherr.webui.auth import SessionManager, hash_password
from usherr.webui.routers import validation_error_response

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "admin-password-123"

SYNTH_LOCALE = "qaa-QZ"

_SYNTH_API_CATALOG: dict[str, Any] = {
    "auth": {
        "authenticationRequired": "QAA-AUTH-REQUIRED",
        "insufficientPermissions": "QAA-FORBIDDEN",
        "invalidCsrf": "QAA-CSRF",
    },
    "docs": {"notFound": "QAA-DOC-MISSING"},
    "http": {
        "notFound": "QAA-NOT-FOUND",
        "unknownSettingKey": "QAA-UNKNOWN-KEY {{setting}}",
    },
    "session": {"invalidCredentials": "QAA-BAD-CREDENTIALS"},
    "settings": {
        "discord": {
            "token": {
                "help": "QAA-TOKEN-HELP",
                "label": "QAA-TOKEN-LABEL",
            }
        }
    },
    "setup": {
        "checks": {
            "configuration": {
                "detail": "QAA-CONFIG-DETAIL",
                "label": "QAA-CONFIG-LABEL",
            },
            "encryption": {
                "detail": "QAA-ENC-DETAIL",
                "label": "QAA-ENC-LABEL",
            },
        },
        "encryptionNotConfigured": "QAA-ENC-MISSING",
    },
    "validation": {
        "failed": "QAA-VALIDATION-FAILED",
        "locale": "QAA-LOCALE '{{setting}}' in {{locales}}",
        "url": "QAA-URL '{{setting}}'{{env}}",
    },
}


def _install_synthetic_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        i18n_module,
        "_CATALOGS",
        {
            "en": {"api": {}},
            SYNTH_LOCALE: {"api": _SYNTH_API_CATALOG},
        },
    )


class FakeJobs:
    def __init__(self) -> None:
        self.submitted: list[tuple[str, Any]] = []
        self.locales: list[str] = []
        self.records: dict[str, dict[str, Any]] = {}

    async def submit(self, kind: str, target: Any = None, *, locale: str = "en") -> str:
        self.submitted.append((kind, target))
        self.locales.append(locale)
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
    seed_admin: bool = True,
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
    if seed_admin and not await runtime.session_manager.bootstrapped():
        await runtime.session_manager.create_admin(ADMIN_USERNAME, ADMIN_PASSWORD)
    return runtime


def _client(runtime: FakeRuntime, *, authenticated: bool = True) -> TestClient:
    client = TestClient(create_app(runtime))
    if authenticated:
        response = client.post(
            "/api/auth/login",
            json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
        )
        assert response.status_code == 200, response.text
    return client


def _login_as(
    runtime: FakeRuntime, username: str, password: str
) -> tuple[TestClient, dict[str, Any]]:
    client = TestClient(create_app(runtime))
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return client, response.json()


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
    assert response.headers["cache-control"] == "no-store"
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
    fresh = _client(runtime, authenticated=False)
    response = fresh.post(
        "/api/setup/draft",
        json={"step": 1, "values": {}},
        headers={"X-CSRF-Token": "anything"},
    )
    assert response.status_code == 401


async def test_bootstrap_login_logout_and_password_change(
    repository: Repository,
) -> None:
    runtime = await _make_runtime(repository, seed_admin=False)
    client = _client(runtime, authenticated=False)
    session = _session(client)
    assert session["authenticated"] is False
    assert session["bootstrapped"] is False
    assert session["user"] is None
    assert session["csrf_token"] == ""
    assert client.get("/api/settings").status_code == 401

    # Bootstrap validation failures.
    bad = client.post(
        "/api/auth/bootstrap",
        json={"username": "a", "password": "short"},
    )
    assert bad.status_code == 422
    created = client.post(
        "/api/auth/bootstrap",
        json={"username": "firstadmin", "password": "long-enough-password"},
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["authenticated"] is True
    assert body["bootstrapped"] is True
    assert body["user"]["username"] == "firstadmin"
    assert body["user"]["is_admin"] is True
    assert body["csrf_token"]
    assert "set-cookie" in created.headers
    csrf = body["csrf_token"]
    headers = {"X-CSRF-Token": csrf}

    # Bootstrap is only allowed once.
    again = client.post(
        "/api/auth/bootstrap",
        json={"username": "second", "password": "long-enough-password"},
    )
    assert again.status_code == 409

    # Logout requires CSRF and actually signs out.
    assert client.post("/api/auth/logout").status_code == 403
    logged_out = client.post("/api/auth/logout", headers=headers)
    assert logged_out.status_code == 200
    assert _session(client)["authenticated"] is False
    assert client.get("/api/settings").status_code == 401

    # Login with bad credentials then good credentials.
    wrong = client.post(
        "/api/auth/login",
        json={"username": "firstadmin", "password": "wrong-password-123"},
    )
    assert wrong.status_code == 401
    logged_in = client.post(
        "/api/auth/login",
        json={"username": "firstadmin", "password": "long-enough-password"},
    )
    assert logged_in.status_code == 200, logged_in.text
    assert logged_in.json()["authenticated"] is True
    assert logged_in.json()["user"]["username"] == "firstadmin"
    csrf = logged_in.json()["csrf_token"]
    headers = {"X-CSRF-Token": csrf}
    assert client.get("/api/settings").status_code == 200

    # Password change validates current password and new password length.
    assert (
        client.post(
            "/api/auth/password",
            json={
                "current_password": "wrong-password-123",
                "new_password": "another-long-password",
            },
            headers=headers,
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/password",
            json={
                "current_password": "long-enough-password",
                "new_password": "short",
            },
            headers=headers,
        ).status_code
        == 422
    )
    changed = client.post(
        "/api/auth/password",
        json={
            "current_password": "long-enough-password",
            "new_password": "another-long-password",
        },
        headers=headers,
    )
    assert changed.status_code == 200
    assert changed.json() == {"ok": True}
    # Current session stays valid; old password no longer works.
    assert client.get("/api/settings").status_code == 200
    other = _client(runtime, authenticated=False)
    assert (
        other.post(
            "/api/auth/login",
            json={"username": "firstadmin", "password": "long-enough-password"},
        ).status_code
        == 401
    )
    assert (
        other.post(
            "/api/auth/login",
            json={"username": "firstadmin", "password": "another-long-password"},
        ).status_code
        == 200
    )


async def test_login_rate_limit(repository: Repository) -> None:
    runtime = await _make_runtime(repository)
    client = _client(runtime, authenticated=False)
    for _ in range(10):
        response = client.post(
            "/api/auth/login",
            json={"username": ADMIN_USERNAME, "password": "wrong-password-123"},
        )
        assert response.status_code == 401
    limited = client.post(
        "/api/auth/login",
        json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
    )
    assert limited.status_code == 429


async def test_bootstrap_rate_limit(repository: Repository) -> None:
    runtime = await _make_runtime(repository, seed_admin=False)
    client = _client(runtime, authenticated=False)
    for _ in range(10):
        response = client.post(
            "/api/auth/bootstrap",
            json={"username": "a", "password": "short"},
        )
        assert response.status_code == 422
    limited = client.post(
        "/api/auth/bootstrap",
        json={"username": "firstadmin", "password": "long-enough-password"},
    )
    assert limited.status_code == 429
    assert await repository.count_webui_users() == 0


async def test_bootstrap_concurrent_requests_have_one_winner(
    repository: Repository,
) -> None:
    runtime = await _make_runtime(repository, seed_admin=False)
    app = create_app(runtime)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        responses = await asyncio.gather(
            client.post(
                "/api/auth/bootstrap",
                json={"username": "firstadmin", "password": "long-enough-password"},
            ),
            client.post(
                "/api/auth/bootstrap",
                json={"username": "secondadmin", "password": "long-enough-password"},
            ),
        )
    statuses = sorted(response.status_code for response in responses)
    assert statuses == [200, 409]
    assert await repository.count_webui_users() == 1
    winner = next(response for response in responses if response.status_code == 200)
    assert winner.json()["user"]["is_admin"] is True
    assert winner.json()["authenticated"] is True


async def test_users_management_presets_validation_and_last_admin(
    repository: Repository,
) -> None:
    runtime = await _make_runtime(repository)
    admin = _client(runtime)
    admin_csrf = _csrf(admin)
    admin_headers = {"X-CSRF-Token": admin_csrf}

    listing = admin.get("/api/users")
    assert listing.status_code == 200
    assert len(listing.json()) == 1
    admin_user = listing.json()[0]
    assert admin_user["username"] == ADMIN_USERNAME
    assert admin_user["is_admin"] is True
    assert "password_hash" not in admin_user
    admin_id = admin_user["id"]

    # Validation errors.
    for payload, expected in (
        ({"username": "x", "password": ADMIN_PASSWORD, "permissions": []}, 422),
        ({"username": "viewer", "password": "short", "permissions": []}, 422),
        (
            {
                "username": "viewer",
                "password": ADMIN_PASSWORD,
                "permissions": ["bogus:permission"],
            },
            422,
        ),
        (
            {
                "username": "viewer",
                "password": ADMIN_PASSWORD,
                "permissions": [],
                "preset": "nope",
            },
            422,
        ),
    ):
        response = admin.post("/api/users", json=payload, headers=admin_headers)
        assert response.status_code == expected, (payload, response.text)

    read_only = admin.post(
        "/api/users",
        json={
            "username": "viewer",
            "password": ADMIN_PASSWORD,
            "permissions": [],
            "preset": "read_only",
        },
        headers=admin_headers,
    )
    assert read_only.status_code == 201, read_only.text
    viewer = read_only.json()
    assert viewer["is_admin"] is False
    assert set(viewer["permissions"]) == {"settings:read", "webhooks:read"}
    assert "password_hash" not in viewer
    duplicate = admin.post(
        "/api/users",
        json={"username": "VIEWER", "password": ADMIN_PASSWORD, "permissions": []},
        headers=admin_headers,
    )
    assert duplicate.status_code == 409

    operator = admin.post(
        "/api/users",
        json={
            "username": "operator",
            "password": ADMIN_PASSWORD,
            "permissions": ["users:manage"],
            "preset": "operator",
        },
        headers=admin_headers,
    )
    assert operator.status_code == 201
    assert "settings:write" in operator.json()["permissions"]
    assert "users:manage" not in operator.json()["permissions"]

    custom = admin.post(
        "/api/users",
        json={
            "username": "custom",
            "password": ADMIN_PASSWORD,
            "permissions": ["security:reveal", "security:reveal"],
            "preset": "custom",
        },
        headers=admin_headers,
    )
    assert custom.status_code == 201
    assert custom.json()["permissions"] == ["security:reveal"]

    # Update permissions, disable/re-enable, change password.
    updated = admin.put(
        f"/api/users/{viewer['id']}",
        json={"permissions": ["settings:read"], "disabled": True},
        headers=admin_headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["permissions"] == ["settings:read"]
    assert updated.json()["disabled"] is True
    # Disabled users cannot log in.
    assert (
        TestClient(create_app(runtime))
        .post(
            "/api/auth/login",
            json={"username": "viewer", "password": ADMIN_PASSWORD},
        )
        .status_code
        == 401
    )
    assert (
        admin.put(
            f"/api/users/{viewer['id']}",
            json={"permissions": ["bogus"]},
            headers=admin_headers,
        ).status_code
        == 422
    )
    assert (
        admin.put(
            f"/api/users/{viewer['id']}",
            json={"password": "short"},
            headers=admin_headers,
        ).status_code
        == 422
    )
    password_reset = admin.put(
        f"/api/users/{viewer['id']}",
        json={"disabled": False, "password": "new-viewer-password"},
        headers=admin_headers,
    )
    assert password_reset.status_code == 200
    viewer_client, _ = _login_as(runtime, "viewer", "new-viewer-password")
    assert viewer_client.get("/api/settings").status_code == 200

    # Password reset from the management endpoint revokes existing sessions.
    admin.put(
        f"/api/users/{viewer['id']}",
        json={"password": "another-viewer-password"},
        headers=admin_headers,
    )
    assert viewer_client.get("/api/settings").status_code == 401

    # Missing users and last-admin protection.
    assert (
        admin.put("/api/users/999", json={"disabled": True}, headers=admin_headers).status_code
        == 404
    )
    assert admin.delete("/api/users/999", headers=admin_headers).status_code == 404
    assert (
        admin.put(
            f"/api/users/{admin_id}", json={"disabled": True}, headers=admin_headers
        ).status_code
        == 409
    )
    assert admin.delete(f"/api/users/{admin_id}", headers=admin_headers).status_code == 409

    # A non-last admin can be disabled/deleted.
    second_admin = await repository.create_webui_user(
        "secondadmin",
        hash_password("second-admin-password"),
        ["settings:read"],
        is_admin=True,
    )
    deleted = admin.delete(f"/api/users/{second_admin['id']}", headers=admin_headers)
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True, "id": second_admin["id"]}
    delete_viewer = admin.delete(f"/api/users/{viewer['id']}", headers=admin_headers)
    assert delete_viewer.status_code == 200
    remaining = admin.get("/api/users").json()
    assert {user["username"] for user in remaining} == {
        ADMIN_USERNAME,
        "operator",
        "custom",
    }


async def test_disable_revokes_sessions_and_reenable_keeps_old_cookie_invalid(
    repository: Repository,
) -> None:
    runtime = await _make_runtime(repository)
    admin = _client(runtime)
    admin_headers = {"X-CSRF-Token": _csrf(admin)}
    created = admin.post(
        "/api/users",
        json={
            "username": "viewer",
            "password": ADMIN_PASSWORD,
            "permissions": ["settings:read"],
        },
        headers=admin_headers,
    )
    assert created.status_code == 201
    viewer_id = created.json()["id"]
    viewer, viewer_session = _login_as(runtime, "viewer", ADMIN_PASSWORD)
    old_cookie = viewer.cookies.get("usherr_session")
    assert old_cookie
    assert viewer.get("/api/settings").status_code == 200
    assert viewer_session["authenticated"] is True

    async with repository.read() as conn:
        cursor = await conn.execute(
            "SELECT COUNT(*) FROM webui_sessions WHERE user_id = ?", (viewer_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
    assert row is not None and int(row[0]) == 1

    disabled = admin.put(
        f"/api/users/{viewer_id}",
        json={"disabled": True},
        headers=admin_headers,
    )
    assert disabled.status_code == 200
    async with repository.read() as conn:
        cursor = await conn.execute(
            "SELECT COUNT(*) FROM webui_sessions WHERE user_id = ?", (viewer_id,)
        )
        row = await cursor.fetchone()
        await cursor.close()
    assert row is not None and int(row[0]) == 0
    assert viewer.get("/api/settings").status_code == 401

    reenabled = admin.put(
        f"/api/users/{viewer_id}",
        json={"disabled": False},
        headers=admin_headers,
    )
    assert reenabled.status_code == 200
    # The old cookie remains invalid after re-enabling.
    stale = TestClient(create_app(runtime))
    stale.cookies.set("usherr_session", old_cookie)
    assert stale.get("/api/settings").status_code == 401
    # A fresh login still works.
    viewer_again, _ = _login_as(runtime, "viewer", ADMIN_PASSWORD)
    assert viewer_again.get("/api/settings").status_code == 200


async def test_permission_enforcement_and_admin_bypass(
    repository: Repository, base_env: dict[str, str]
) -> None:
    runtime = await _make_runtime(repository, base_env)
    admin = _client(runtime)
    admin_headers = {"X-CSRF-Token": _csrf(admin)}

    created = admin.post(
        "/api/users",
        json={
            "username": "viewer",
            "password": ADMIN_PASSWORD,
            "permissions": [],
            "preset": "read_only",
        },
        headers=admin_headers,
    )
    assert created.status_code == 201
    viewer, viewer_session = _login_as(runtime, "viewer", ADMIN_PASSWORD)
    viewer_headers = {"X-CSRF-Token": viewer_session["csrf_token"]}
    assert viewer_session["user"]["permissions"] == ["settings:read", "webhooks:read"]

    # Read endpoints allowed by read-only permissions.
    assert viewer.get("/api/settings").status_code == 200
    assert viewer.get("/api/settings/export").status_code == 200
    assert viewer.get("/api/webhooks").status_code == 200
    assert viewer.get("/api/webhooks/deliveries").status_code == 200
    assert viewer.get("/api/system/status").status_code == 200
    assert viewer.get("/api/system/logs").status_code == 200
    assert viewer.get("/api/jobs").status_code == 200
    assert viewer.get("/api/jobs/missing").status_code == 404
    assert viewer.get("/api/docs").status_code == 200

    # Write/manage endpoints denied with 403.
    assert (
        viewer.put(
            "/api/settings/discord.admin_channel_id",
            json={"value": "1"},
            headers=viewer_headers,
        ).status_code
        == 403
    )
    assert (
        viewer.post(
            "/api/settings/bulk",
            json={"values": {"onboarding.auto_invite": False}},
            headers=viewer_headers,
        ).status_code
        == 403
    )
    assert viewer.get("/api/settings/discord.token/reveal").status_code == 403
    assert viewer.get("/api/settings/export?include_secrets=true").status_code == 403
    assert viewer.post("/api/settings/encryption/apply", headers=viewer_headers).status_code == 403
    assert viewer.get("/api/setup/state").status_code == 403
    assert (
        viewer.post(
            "/api/setup/draft", json={"step": 1, "values": {}}, headers=viewer_headers
        ).status_code
        == 403
    )
    assert viewer.post("/api/setup/finish", headers=viewer_headers).status_code == 403
    assert viewer.post("/api/system/bot/restart", headers=viewer_headers).status_code == 403
    assert (
        viewer.post("/api/webhooks", json=_webhook_payload(), headers=viewer_headers).status_code
        == 403
    )
    assert (
        viewer.put("/api/webhooks/1", json=_webhook_payload(), headers=viewer_headers).status_code
        == 403
    )
    assert viewer.delete("/api/webhooks/1", headers=viewer_headers).status_code == 403
    assert viewer.post("/api/webhooks/1/test", headers=viewer_headers).status_code == 403
    assert (
        viewer.post("/api/webhooks/deliveries/1/retry", headers=viewer_headers).status_code == 403
    )
    assert (
        viewer.post("/api/jobs", json={"kind": "test_wizarr"}, headers=viewer_headers).status_code
        == 403
    )
    assert viewer.get("/api/users").status_code == 403
    assert (
        viewer.post(
            "/api/users",
            json={"username": "x2", "password": ADMIN_PASSWORD, "permissions": []},
            headers=viewer_headers,
        ).status_code
        == 403
    )

    # Admin bypasses permissions on everything.
    assert admin.get("/api/setup/state").status_code == 200
    assert admin.get("/api/users").status_code == 200
    assert admin.get("/api/settings/discord.token/reveal").status_code == 200
    assert admin.get("/api/settings/export?include_secrets=true").status_code == 200

    # A restricted user with selected permissions gets exactly those endpoints.
    custom = admin.post(
        "/api/users",
        json={
            "username": "writer",
            "password": ADMIN_PASSWORD,
            "permissions": ["settings:read", "settings:write", "security:manage"],
            "preset": "custom",
        },
        headers=admin_headers,
    )
    assert custom.status_code == 201
    writer, writer_session = _login_as(runtime, "writer", ADMIN_PASSWORD)
    writer_headers = {"X-CSRF-Token": writer_session["csrf_token"]}
    assert (
        writer.put(
            "/api/settings/discord.admin_channel_id",
            json={"value": "98765"},
            headers=writer_headers,
        ).status_code
        == 200
    )
    assert writer.post("/api/settings/encryption/apply", headers=writer_headers).status_code == 200
    assert (
        writer.post(
            "/api/jobs", json={"kind": "apply_encryption"}, headers=writer_headers
        ).status_code
        == 200
    )
    # test_* jobs need settings:write, which this user has.
    assert (
        writer.post("/api/jobs", json={"kind": "test_wizarr"}, headers=writer_headers).status_code
        == 200
    )
    assert writer.get("/api/setup/state").status_code == 403
    assert (
        writer.post("/api/webhooks", json=_webhook_payload(), headers=writer_headers).status_code
        == 403
    )
    assert writer.get("/api/users").status_code == 403

    # A webhooks-only user can manage webhooks but not settings.
    hooks_user = admin.post(
        "/api/users",
        json={
            "username": "hooks",
            "password": ADMIN_PASSWORD,
            "permissions": ["webhooks:read", "webhooks:write"],
            "preset": "custom",
        },
        headers=admin_headers,
    )
    assert hooks_user.status_code == 201
    hooker, hooker_session = _login_as(runtime, "hooks", ADMIN_PASSWORD)
    hooker_headers = {"X-CSRF-Token": hooker_session["csrf_token"]}
    assert hooker.get("/api/webhooks").status_code == 200
    created_hook = hooker.post("/api/webhooks", json=_webhook_payload(), headers=hooker_headers)
    assert created_hook.status_code == 201
    assert hooker.get("/api/settings").status_code == 403

    # A webhooks-only user can create and poll test_webhook jobs.
    webhook_test = hooker.post(
        f"/api/webhooks/{created_hook.json()['id']}/test", headers=hooker_headers
    )
    assert webhook_test.status_code == 200
    webhook_test_job_id = webhook_test.json()["job_id"]
    polled = hooker.get(f"/api/jobs/{webhook_test_job_id}")
    assert polled.status_code == 200
    assert polled.json()["id"] == webhook_test_job_id
    assert polled.json()["kind"] == "test_webhook"
    assert hooker.get("/api/jobs").status_code == 200
    direct = hooker.post(
        "/api/jobs",
        json={"kind": "test_webhook", "target": created_hook.json()["name"]},
        headers=hooker_headers,
    )
    assert direct.status_code == 200
    assert hooker.get(f"/api/jobs/{direct.json()['id']}").status_code == 200
    # Non-webhook jobs still require their own permissions.
    assert (
        hooker.post("/api/jobs", json={"kind": "test_wizarr"}, headers=hooker_headers).status_code
        == 403
    )

    # security:reveal user can reveal and export secrets.
    revealer = admin.post(
        "/api/users",
        json={
            "username": "revealer",
            "password": ADMIN_PASSWORD,
            "permissions": ["settings:read", "security:reveal"],
            "preset": "custom",
        },
        headers=admin_headers,
    )
    assert revealer.status_code == 201
    reveal_client, _ = _login_as(runtime, "revealer", ADMIN_PASSWORD)
    assert reveal_client.get("/api/settings/discord.token/reveal").status_code == 200
    assert reveal_client.get("/api/settings/export?include_secrets=true").status_code == 200

    # Users with users:manage can manage non-admin users with permissions they hold.
    manager_user = admin.post(
        "/api/users",
        json={
            "username": "useradmin",
            "password": ADMIN_PASSWORD,
            "permissions": ["users:manage", "settings:read", "webhooks:read"],
            "preset": "custom",
        },
        headers=admin_headers,
    )
    assert manager_user.status_code == 201
    useradmin, useradmin_session = _login_as(runtime, "useradmin", ADMIN_PASSWORD)
    useradmin_headers = {"X-CSRF-Token": useradmin_session["csrf_token"]}
    assert useradmin.get("/api/users").status_code == 200
    created_by_manager = useradmin.post(
        "/api/users",
        json={
            "username": "madebyuseradmin",
            "password": ADMIN_PASSWORD,
            "permissions": ["settings:read"],
        },
        headers=useradmin_headers,
    )
    assert created_by_manager.status_code == 201

    # users:manage cannot touch admin accounts.
    admin_id = next(
        user["id"] for user in admin.get("/api/users").json() if user["username"] == ADMIN_USERNAME
    )
    assert (
        useradmin.put(
            f"/api/users/{admin_id}",
            json={"password": "hijacked-admin-password"},
            headers=useradmin_headers,
        ).status_code
        == 403
    )
    assert (
        useradmin.put(
            f"/api/users/{admin_id}",
            json={"permissions": ["settings:read"]},
            headers=useradmin_headers,
        ).status_code
        == 403
    )
    assert (
        useradmin.put(
            f"/api/users/{admin_id}", json={"disabled": True}, headers=useradmin_headers
        ).status_code
        == 403
    )
    assert useradmin.delete(f"/api/users/{admin_id}", headers=useradmin_headers).status_code == 403

    # users:manage cannot grant permissions it does not hold or privileged ones.
    for payload in (
        {
            "username": "escalated1",
            "password": ADMIN_PASSWORD,
            "permissions": ["settings:write"],
        },
        {
            "username": "escalated2",
            "password": ADMIN_PASSWORD,
            "permissions": ["security:manage"],
        },
        {
            "username": "escalated3",
            "password": ADMIN_PASSWORD,
            "permissions": ["users:manage"],
        },
        {
            "username": "escalated4",
            "password": ADMIN_PASSWORD,
            "permissions": [],
            "preset": "operator",
        },
    ):
        response = useradmin.post("/api/users", json=payload, headers=useradmin_headers)
        assert response.status_code == 403, (payload, response.text)

    # Editing an existing non-admin user to add an ungrantable permission is denied too.
    created_target = created_by_manager.json()
    assert (
        useradmin.put(
            f"/api/users/{created_target['id']}",
            json={"permissions": ["settings:read", "security:manage"]},
            headers=useradmin_headers,
        ).status_code
        == 403
    )

    # A normal restricted user the caller can grant succeeds.
    normal = useradmin.post(
        "/api/users",
        json={
            "username": "normaloperator",
            "password": ADMIN_PASSWORD,
            "permissions": ["settings:read", "webhooks:read"],
        },
        headers=useradmin_headers,
    )
    assert normal.status_code == 201, normal.text
    assert normal.json()["is_admin"] is False
    assert set(normal.json()["permissions"]) == {"settings:read", "webhooks:read"}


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
        login = await client.post(
            "/api/auth/login",
            json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
        )
        assert login.status_code == 200
        csrf = login.json()["csrf_token"]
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


async def test_localized_docs_and_dotted_slug_validation(
    repository: Repository,
    tmp_path: Path,
) -> None:
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "getting-started.md").write_text(
        "# Getting Started\n\nEnglish content.\n", encoding="utf-8"
    )
    (docs_dir / "getting-started.de.md").write_text(
        "# Erste Schritte\n\nDeutscher Inhalt.\n", encoding="utf-8"
    )
    (docs_dir / "getting-started.pt-BR.md").write_text(
        "# Primeiros passos\n\nConteúdo em português.\n", encoding="utf-8"
    )
    (docs_dir / "getting-started.PT-BR.md").write_text(
        "# Invalid case\n\nShould not be indexed.\n", encoding="utf-8"
    )
    (docs_dir / "custom-guide.fr.md").write_text("Contenu sans titre.\n", encoding="utf-8")

    runtime = await _make_runtime(repository)
    runtime.docs_dir = docs_dir
    client = _client(runtime)
    _session(client)

    index = client.get("/api/docs")
    assert index.status_code == 200
    entries = {entry["slug"]: entry for entry in index.json()}
    assert entries["getting-started"] == {
        "slug": "getting-started",
        "title": "Getting Started",
        "section": "Getting Started",
        "lang": "en",
        "base": "getting-started",
    }
    assert entries["getting-started.de"] == {
        "slug": "getting-started.de",
        "title": "Erste Schritte",
        "section": "Getting Started",
        "lang": "de",
        "base": "getting-started",
    }
    assert entries["getting-started.pt-BR"]["section"] == "Getting Started"
    assert entries["getting-started.pt-BR"]["lang"] == "pt-BR"
    assert entries["getting-started.pt-BR"]["base"] == "getting-started"
    assert entries["custom-guide.fr"] == {
        "slug": "custom-guide.fr",
        "title": "Custom Guide",
        "section": "Documentation",
        "lang": "fr",
        "base": "custom-guide",
    }
    assert "getting-started.PT-BR" not in entries

    # Index entries must always be fetchable.
    for slug in entries:
        response = client.get(f"/api/docs/{slug}")
        assert response.status_code == 200, (slug, response.status_code)

    for route in (
        "/api/docs/getting-started.de",
        "/api/docs/getting-started.de.md",
        "/api/docs/getting-started.pt-BR",
    ):
        response = client.get(route)
        assert response.status_code == 200, (route, response.status_code)
        assert response.json()["markdown"]

    for bad_slug in (
        "getting-started.",
        "getting-started..md",
        "getting-started.de.extra",
        "getting-started.DE",
        "getting-started.123",
        "getting-started.d",
    ):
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


def test_localized_validation_error_response(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_synthetic_catalog(monkeypatch)
    empty = validation_error_response([], locale=SYNTH_LOCALE)
    assert empty.status_code == 422
    assert json.loads(empty.body) == {
        "detail": "QAA-VALIDATION-FAILED",
        "errors": [],
    }
    default_empty = validation_error_response([])
    assert json.loads(default_empty.body)["detail"] == "Validation failed"
    filled = validation_error_response(["first", "second"], locale=SYNTH_LOCALE)
    assert json.loads(filled.body) == {
        "detail": "first; second",
        "errors": ["first", "second"],
    }


async def test_api_locale_header_default_setting_and_discord_independence(
    repository: Repository,
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = await _make_runtime(repository, base_env)
    _install_synthetic_catalog(monkeypatch)
    client = _client(runtime)
    csrf = _csrf(client)

    # Header selects the localized label and validation prose.
    localized = client.get("/api/settings", headers={"X-Usherr-Locale": SYNTH_LOCALE})
    assert localized.status_code == 200
    localized_entries = {
        entry["key"]: entry for group in localized.json()["groups"].values() for entry in group
    }
    assert localized_entries["discord.token"]["label"] == "QAA-TOKEN-LABEL"
    assert localized_entries["discord.token"]["help"] == "QAA-TOKEN-HELP"

    english = client.get("/api/settings")
    english_entries = {
        entry["key"]: entry for group in english.json()["groups"].values() for entry in group
    }
    assert english_entries["discord.token"]["label"] == "Discord Bot Token"
    assert (
        english_entries["discord.token"]["help"] == "Bot token from the Discord Developer Portal."
    )

    state = client.get("/api/setup/state", headers={"X-Usherr-Locale": SYNTH_LOCALE})
    assert state.status_code == 200
    checks = {check["name"]: check for check in state.json()["checks"]}
    assert checks["configuration"]["label"] == "QAA-CONFIG-LABEL"
    assert checks["configuration"]["detail"] == "QAA-CONFIG-DETAIL"
    assert checks["encryption"]["label"] == "QAA-ENC-LABEL"
    assert checks["encryption"]["detail"] == "QAA-ENC-MISSING"

    state_en = client.get("/api/setup/state").json()
    checks_en = {check["name"]: check for check in state_en["checks"]}
    assert checks_en["configuration"]["label"] == "Configuration"
    assert checks_en["configuration"]["detail"] == "All required settings are present"
    assert checks_en["encryption"]["label"] == "Encryption"
    assert (
        checks_en["encryption"]["detail"]
        == "Encryption key is not configured; secrets are stored in plaintext"
    )

    # Validation errors from settings_store and routers follow the header locale.
    invalid = client.put(
        "/api/settings/wizarr.url",
        json={"value": "not-a-url"},
        headers={"X-CSRF-Token": csrf, "X-Usherr-Locale": SYNTH_LOCALE},
    )
    assert invalid.status_code == 422
    assert invalid.json()["errors"] == ["QAA-URL 'wizarr.url' (WIZARR_URL)"]
    unknown = client.put(
        "/api/settings/not.a.key",
        json={"value": "x"},
        headers={"X-CSRF-Token": csrf, "X-Usherr-Locale": SYNTH_LOCALE},
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == "QAA-UNKNOWN-KEY not.a.key"
    bad_locale = client.put(
        "/api/settings/webui.default_locale",
        json={"value": "fr-FR"},
        headers={"X-CSRF-Token": csrf, "X-Usherr-Locale": SYNTH_LOCALE},
    )
    assert bad_locale.status_code == 422
    assert bad_locale.json()["errors"] == ["QAA-LOCALE 'webui.default_locale' in en, qaa-QZ"]

    # 401/auth and 403/CSRF dependency errors use the header too.
    fresh = _client(runtime, authenticated=False)
    unauth = fresh.get("/api/settings", headers={"X-Usherr-Locale": SYNTH_LOCALE})
    assert unauth.status_code == 401
    assert unauth.json()["detail"] == "QAA-AUTH-REQUIRED"
    assert fresh.get("/api/settings").json()["detail"] == "Authentication required"
    bad_csrf = client.post(
        "/api/setup/draft",
        json={"step": 1, "values": {}},
        headers={"X-CSRF-Token": "wrong", "X-Usherr-Locale": SYNTH_LOCALE},
    )
    assert bad_csrf.status_code == 403
    assert bad_csrf.json()["detail"] == "QAA-CSRF"

    # Docs 404 and app-level 404/validation fallbacks are localized via api.* keys.
    missing_doc = client.get("/api/docs/missing", headers={"X-Usherr-Locale": SYNTH_LOCALE})
    assert missing_doc.status_code == 404
    assert missing_doc.json()["detail"] == "QAA-DOC-MISSING"
    assert client.get("/api/docs/missing").json()["detail"] == "document not found"
    missing_api = client.get("/api/unknown", headers={"X-Usherr-Locale": SYNTH_LOCALE})
    assert missing_api.status_code == 404
    assert missing_api.json()["detail"] == "QAA-NOT-FOUND"
    assert client.get("/api/unknown").json()["detail"] == "Not Found"

    # Job submission carries the resolved request locale.
    applied = client.post(
        "/api/settings/encryption/apply",
        headers={"X-CSRF-Token": csrf, "X-Usherr-Locale": SYNTH_LOCALE},
    )
    assert applied.status_code == 200
    assert runtime.jobs.locales[-1] == SYNTH_LOCALE

    # Absent header uses webui.default_locale, never discord.locale.
    original_settings = runtime.settings
    runtime.settings = replace(original_settings, default_locale=SYNTH_LOCALE, discord_locale="en")
    default_localized = client.get("/api/settings")
    default_entries = {
        entry["key"]: entry
        for group in default_localized.json()["groups"].values()
        for entry in group
    }
    assert default_entries["discord.token"]["label"] == "QAA-TOKEN-LABEL"
    header_override = client.get("/api/settings", headers={"X-Usherr-Locale": "en"})
    override_entries = {
        entry["key"]: entry
        for group in header_override.json()["groups"].values()
        for entry in group
    }
    assert override_entries["discord.token"]["label"] == "Discord Bot Token"
    runtime.settings = replace(original_settings, default_locale="en", discord_locale=SYNTH_LOCALE)
    discord_only = client.get("/api/settings")
    discord_entries = {
        entry["key"]: entry for group in discord_only.json()["groups"].values() for entry in group
    }
    assert discord_entries["discord.token"]["label"] == "Discord Bot Token"
    runtime.settings = original_settings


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
    login = client.post(
        "/api/auth/login",
        json={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
    )
    assert login.status_code == 200
    response = client.get("/api/settings")
    assert response.status_code == 500
    # Session manager still works for auth paths.
    assert client.get("/api/session").status_code == 200
