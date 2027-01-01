from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx
import pytest

import usherr.webui.runtime as runtime_module
from usherr.clients.webhooks import DeliveryResponse
from usherr.config import load_bootstrap_settings
from usherr.settings_store import SECRET_KEYS
from usherr.webui.runtime import UsherrRuntime


def _set_env(monkeypatch: pytest.MonkeyPatch, env: dict[str, str], **extra: str) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for key, value in extra.items():
        monkeypatch.setenv(key, value)


def _session_csrf(response: httpx.Response) -> str:
    assert response.status_code == 200, response.text
    token = response.json()["csrf_token"]
    assert token
    return str(token)


async def _bootstrap_admin(client: httpx.AsyncClient) -> str:
    response = await client.post(
        "/api/auth/bootstrap",
        json={"username": "admin", "password": "admin-password-123"},
    )
    assert response.status_code == 200, response.text
    token = response.json()["csrf_token"]
    assert token
    return str(token)


async def _wait_bot_running(runtime: UsherrRuntime, timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while runtime.bot_state != "running":
        if loop.time() > deadline:
            raise AssertionError(f"bot_state remained {runtime.bot_state!r}")
        await asyncio.sleep(0.005)


async def test_seeded_env_setup_draft_finish_starts_bot(
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_env(monkeypatch, base_env)

    class FakeBot:
        instances: list[FakeBot] = []
        gate: asyncio.Event = asyncio.Event()

        def __init__(self, settings: Any, **kwargs: Any) -> None:
            self.settings = settings
            self.kwargs = kwargs
            self.logged_in = False
            self.closed = False
            self.__class__.instances.append(self)

        async def __aenter__(self) -> FakeBot:
            return self

        async def __aexit__(self, *args: Any) -> None:
            self.closed = True

        async def login(self, token: str) -> None:
            assert token == self.settings.discord_token
            self.logged_in = True

        async def connect(self) -> None:
            await self.__class__.gate.wait()

    FakeBot.instances = []
    FakeBot.gate = asyncio.Event()
    monkeypatch.setattr(runtime_module, "UsherrBot", FakeBot)

    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    try:
        transport = httpx.ASGITransport(app=runtime.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://usherr.test") as client:
            session = await client.get("/api/session")
            assert session.status_code == 200
            assert session.json()["bootstrapped"] is False
            csrf = await _bootstrap_admin(client)
            assert session.json()["setup_complete"] is False
            headers = {"X-CSRF-Token": csrf}

            state = await client.get("/api/setup/state")
            assert state.status_code == 200
            state_body = state.json()
            assert "DISCORD_TOKEN" in state_body["seeding_summary"]["env_seeded"]
            assert state_body["checks"][0]["ok"] is True
            assert "discord.token" not in state_body["draft"]
            assert state_body["draft"]["discord.guild_id"] == 111111111111111111
            assert set(SECRET_KEYS) <= set(state_body["configured_secrets"])
            assert "discord.token" in state_body["masked_secrets"]
            assert state_body["sources"]["discord.guild_id"] == "env"

            draft = await client.post(
                "/api/setup/draft",
                json={
                    "step": 7,
                    "values": {
                        "discord.guild_id": "5555555555",
                        "discord.token": "refreshed-token",
                        "onboarding.auto_invite": False,
                        "wizarr.public_url": "https://join.new.test",
                    },
                },
                headers=headers,
            )
            assert draft.status_code == 200, draft.text
            assert draft.json()["step"] == 7
            assert draft.json()["completed_steps"] == [1, 2, 3, 4, 5, 6]
            assert "discord.token" in draft.json()["saved_keys"]

            refreshed_state = (await client.get("/api/setup/state")).json()
            assert "discord.token" not in refreshed_state["draft"]
            assert refreshed_state["draft"]["discord.guild_id"] == "5555555555"
            assert "discord.token" in refreshed_state["configured_secrets"]

            finish = await client.post("/api/setup/finish", headers=headers)
            assert finish.status_code == 200, finish.text
            assert finish.json()["setup_complete"] is True
            assert finish.json()["bot_state"] in ("starting", "running")

            await _wait_bot_running(runtime)
            assert len(FakeBot.instances) == 1
            bot = FakeBot.instances[0]
            assert bot.logged_in is True
            assert bot.kwargs["session"] is runtime.session
            assert bot.kwargs["repo"] is runtime.repo
            assert bot.kwargs["webhooks"] is runtime.webhooks
            assert bot.settings.discord_token == "refreshed-token"
            assert bot.settings.guild_id == 5555555555
            assert bot.settings.auto_invite is False
            assert bot.settings.wizarr_public_url == "https://join.new.test"

            status = await client.get("/api/system/status")
            assert status.status_code == 200
            status_body = status.json()
            assert status_body["setup_complete"] is True
            assert status_body["bot_running"] is True
            assert status_body["bot_state"] == "running"

            session_after = await client.get("/api/session")
            assert session_after.json()["setup_complete"] is True
    finally:
        await runtime.stop()
    assert FakeBot.instances[0].closed is True


async def test_webhook_create_gate_and_outbox_delivery_history(
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_env(monkeypatch, base_env)
    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    try:

        class FakeDeliveryClient:
            def __init__(self) -> None:
                self.calls: list[dict[str, Any]] = []
                self.text = ""

            async def send(
                self,
                hook: Any,
                body: str,
                *,
                event_id: str,
                delivery_id: str,
                attempt: int,
                event_type: str = "",
            ) -> DeliveryResponse:
                self.calls.append(
                    {
                        "hook": hook.name,
                        "body": body,
                        "event_id": event_id,
                        "delivery_id": delivery_id,
                        "attempt": attempt,
                        "event_type": event_type,
                        "headers": dict(hook.headers),
                    }
                )
                return DeliveryResponse(ok=True, status=200, text=self.text, error=None)

        fake_client = FakeDeliveryClient()
        assert runtime.webhooks is not None
        runtime.webhooks.client = fake_client  # type: ignore[assignment]

        transport = httpx.ASGITransport(app=runtime.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://usherr.test") as client:
            csrf = await _bootstrap_admin(client)
            headers = {"X-CSRF-Token": csrf}
            hook_payload = {
                "name": "outbox-hook",
                "enabled": True,
                "url": "https://hooks.test/outbox",
                "method": "POST",
                "events": ["user.mapped"],
                "headers": {"Authorization": "Bearer topsecret"},
                "secret": "signing-secret",
                "timeout_seconds": 20,
                "retries": 2,
                "gate": False,
                "gate_failure": "block",
                "payload": None,
            }
            created = await client.post("/api/webhooks", json=hook_payload, headers=headers)
            assert created.status_code == 201, created.text
            assert created.json()["headers"]["Authorization"] == "••••cret"

            gate_hook_payload = {
                **hook_payload,
                "name": "gate-hook",
                "url": "https://hooks.test/gate",
                "events": ["onboarding.requested"],
                "secret": None,
                "gate": True,
                "gate_failure": "block",
            }
            gate_created = await client.post(
                "/api/webhooks", json=gate_hook_payload, headers=headers
            )
            assert gate_created.status_code == 201, gate_created.text

            # Outbox delivery path: emit a matching event, drain the outbox.
            assert runtime.webhooks is not None
            await runtime.webhooks.emit(
                "user.mapped",
                {"discord": {"id": "123", "username": "alice"}, "source": "test"},
            )
            pending = await runtime.repo.list_pending_deliveries()
            assert len(pending) == 1
            drained = await runtime.webhooks.drain_outbox()
            assert drained == 1
            assert fake_client.calls[-1]["hook"] == "outbox-hook"
            assert fake_client.calls[-1]["event_type"] == "user.mapped"
            assert "user.mapped" in fake_client.calls[-1]["body"]

            # Gate delivery path: synchronous with relay content.
            fake_client.text = json.dumps({"dm_message": "Welcome from n8n"})
            relay = await runtime.webhooks.run_gate(
                "onboarding.requested",
                {"discord": {"id": "456", "username": "bob"}, "source": "test"},
            )
            assert relay.dm_message == "Welcome from n8n"
            assert fake_client.calls[-1]["hook"] == "gate-hook"

            deliveries = await client.get("/api/webhooks/deliveries")
            assert deliveries.status_code == 200
            records = deliveries.json()
            by_hook = {record["hook_name"]: record for record in records}
            assert set(by_hook) == {"outbox-hook", "gate-hook"}
            assert by_hook["outbox-hook"]["status"] == "delivered"
            assert by_hook["outbox-hook"]["event_type"] == "user.mapped"
            assert by_hook["outbox-hook"]["headers"]["Authorization"] == "••••cret"
            assert by_hook["gate-hook"]["status"] == "delivered"
            assert by_hook["gate-hook"]["event_type"] == "onboarding.requested"
    finally:
        await runtime.stop()


async def test_encryption_apply_encrypts_plaintext_secrets_and_reveal(
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _set_env(monkeypatch, base_env)
    monkeypatch.delenv("USHERR_ENCRYPTION_KEY", raising=False)
    bootstrap_plain = load_bootstrap_settings()
    plain_runtime = UsherrRuntime(bootstrap_plain)
    await plain_runtime.start()
    try:
        assert plain_runtime.config_store is not None
        assert plain_runtime.config_store.encryption_status()["plaintext_secrets"] == 5
    finally:
        await plain_runtime.stop()

    key = "Z" * 32
    _set_env(monkeypatch, base_env, USHERR_ENCRYPTION_KEY=key)
    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    try:
        status = runtime.config_store.encryption_status()
        assert status["enabled"] is True
        assert status["key_configured"] is True
        assert status["plaintext_secrets"] == 5
        assert status["encrypted_secrets"] == 0

        transport = httpx.ASGITransport(app=runtime.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://usherr.test") as client:
            csrf = await _bootstrap_admin(client)
            headers = {"X-CSRF-Token": csrf}
            settings_response = await client.get("/api/settings")
            assert settings_response.json()["encryption_status"]["plaintext_secrets"] == 5

            apply_response = await client.post("/api/settings/encryption/apply", headers=headers)
            assert apply_response.status_code == 200
            job_id = apply_response.json()["job_id"]

            loop = asyncio.get_running_loop()
            deadline = loop.time() + 3
            job: dict[str, Any] = {}
            while loop.time() < deadline:
                job_response = await client.get(f"/api/jobs/{job_id}")
                assert job_response.status_code == 200
                job = job_response.json()
                if job["status"] in ("done", "failed"):
                    break
                await asyncio.sleep(0.01)
            assert job["status"] == "done", job
            assert job["result"] == {"ok": True, "encrypted_count": 5}

            rows = await runtime.repo.get_settings_map()
            for secret_key in SECRET_KEYS:
                assert rows[secret_key]["encrypted"] == 1
                assert str(rows[secret_key]["value"]).startswith("v1:")
            after_status = runtime.config_store.encryption_status()
            assert after_status["plaintext_secrets"] == 0
            assert after_status["encrypted_secrets"] == 5

            with caplog.at_level(logging.INFO, logger="usherr.webui.settings"):
                reveal = await client.get("/api/settings/discord.token/reveal")
            assert reveal.status_code == 200
            assert reveal.json()["value"] == "test-discord-token"
            assert "revealed secret setting" in caplog.text
            assert "test-discord-token" not in caplog.text

            redacted = (await client.get("/api/settings/export")).json()
            assert redacted["settings"]["discord.token"] == "••••oken"
            full = (await client.get("/api/settings/export?include_secrets=true")).json()
            assert full["settings"]["discord.token"] == "test-discord-token"
            assert full["settings"]["wizarr.api_key"] == "wizarr-api-key"
    finally:
        await runtime.stop()
