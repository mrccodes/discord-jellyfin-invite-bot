from __future__ import annotations

import base64
import copy
import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import FakeClock, FakeNotifier
from usherr import i18n
from usherr.clients.http import ApiError
from usherr.clients.webhooks import DeliveryResponse, HookSpec
from usherr.config import Settings
from usherr.models import (
    DmFailed,
    RelayContent,
    RelayFile,
    TargetUser,
)
from usherr.secrets import SecretStore
from usherr.services.onboarding import OnboardingService
from usherr.services.webhooks import WebhookService
from usherr.settings_store import ConfigStore
from usherr.state import Repository


def make_target(**overrides: Any) -> TargetUser:
    values: dict[str, Any] = {
        "discord_id": "123",
        "username": "alice",
        "display_name": "Alice",
        "roles": (),
    }
    values.update(overrides)
    return TargetUser(**values)


# Synthetic test-only locales/catalogs. These are never shipped and exist only to
# prove locale selection (stored users.locale -> discord.locale -> en). Marker
# values are deliberately non-German pseudo-translations.
SYNTH_A = "xx-AA"
SYNTH_B = "yy-BB"
PREFIX_A = "XA"
PREFIX_B = "XB"


def _marker(prefix: str, template: str) -> str:
    return f"[{prefix}] {template}"


def synthetic_bot(prefix: str) -> dict[str, Any]:
    return {
        "bot": {
            "access": {
                "admin": {
                    "guestpass": _marker(
                        prefix,
                        "gp <@{{uid}}> ({{username}}) {{expires_at}} {{duration}} {{action}}",
                    ),
                    "guestpass_failed": _marker(prefix, "gp failed <@{{uid}}>: {{error}}"),
                    "guestpass_expired_deleted": _marker(prefix, "admin gp deleted <@{{uid}}>"),
                    "guestpass_expired_disabled": _marker(prefix, "admin gp disabled <@{{uid}}>"),
                    "guestpass_reason": _marker(
                        prefix,
                        "gp <@{{uid}}> ({{username}}) {{expires_at}} "
                        "{{duration}} {{action}} {{reason}}",
                    ),
                    "kick_report": _marker(prefix, "report {{report}}"),
                    "reconcile_check_failed": _marker(
                        prefix, "reconcile check <@{{uid}}>: {{error}}"
                    ),
                    "reconcile_update_failed": _marker(
                        prefix, "reconcile update <@{{uid}}>: {{error}}"
                    ),
                    "suspended": _marker(prefix, "suspended <@{{uid}}> ({{username}})"),
                    "suspended_reason": _marker(
                        prefix, "suspended <@{{uid}}> ({{username}}): {{reason}}"
                    ),
                    "suspension_ended": _marker(prefix, "suspension ended <@{{uid}}>"),
                    "unblocked": _marker(prefix, "unblocked <@{{uid}}> {{actor}}"),
                    "unsuspended": _marker(prefix, "unsuspended <@{{uid}}> ({{username}})"),
                },
                "dm": {
                    "guestpass_active": _marker(prefix, "gp active {{greeting}} {{expires_at}}"),
                    "guestpass_active_reason": _marker(
                        prefix, "gp active {{greeting}} {{expires_at}} {{reason}}"
                    ),
                    "guestpass_expired_disabled": _marker(prefix, "gp expired disabled"),
                    "guestpass_expired_removed": _marker(prefix, "gp expired removed"),
                    "restored": _marker(prefix, "restored"),
                    "suspended": _marker(prefix, "suspended {{until}}"),
                    "suspended_reason": _marker(prefix, "suspended {{until}} {{reason}}"),
                },
                "guestpass": {
                    "granted_summary": _marker(prefix, "granted {{username}}"),
                    "invite_sent": _marker(prefix, "invite sent {{username}} {{duration}}"),
                    "invite_sent_summary": _marker(prefix, "invite sent {{username}}"),
                },
                "kick": {
                    "preview": _marker(prefix, "kick preview"),
                    "preview_summary": _marker(prefix, "kick preview summary"),
                },
                "suspend": {"summary": _marker(prefix, "suspended {{username}}")},
                "unblock": {
                    "done": _marker(prefix, "unblocked {{username}} done"),
                    "summary": _marker(prefix, "unblocked {{username}}"),
                },
                "unsuspend": {"summary": _marker(prefix, "unsuspended {{username}}")},
            },
            "common": {
                "blocklisted": _marker(prefix, "blocklisted"),
                "jellyfin_query_failed": _marker(prefix, "jellyfin query {{error}}"),
            },
            "invite": {
                "admin": {
                    "dm_failed": _marker(prefix, "admin dm failed <@{{uid}}>"),
                },
                "dm": {
                    "greeting": _marker(prefix, "hi {{greeting}}"),
                    "guestpass_no_expiry": _marker(prefix, "gp no expiry {{duration}}"),
                    "guestpass_with_expiry": _marker(
                        prefix, "gp with expiry {{duration}} {{days}}"
                    ),
                    "instructions": _marker(prefix, "instructions"),
                    "single_use": _marker(prefix, "single use"),
                    "single_use_expires": _marker(prefix, "single use {{days}}"),
                },
                "gate_blocked": _marker(prefix, "gate blocked"),
                "gate_blocked_summary": _marker(prefix, "gate blocked summary"),
                "sent": {
                    "summary": _marker(prefix, "invite sent {{username}}"),
                    "user_facing": _marker(prefix, "invite sent user facing"),
                },
            },
            "membership": {
                "admin": {
                    "auto_invite_failed": _marker(
                        prefix, "admin auto invite failed <@{{uid}}> {{username}} {{error}}"
                    ),
                },
            },
            "notifications": {
                "admin": {
                    "swap_forbidden": _marker(prefix, "admin swap forbidden <@{{uid}}>"),
                    "hide_channel_failed": _marker(
                        prefix, "admin hide failed {{channel_id}} {{uid}}"
                    ),
                },
            },
            "onboarding": {
                "admin": {
                    "linked": _marker(prefix, "admin linked <@{{uid}}> {{actor}}"),
                    "mapped": _marker(prefix, "admin mapped <@{{uid}}>"),
                },
                "dm": {"mapped": _marker(prefix, "mapped dm")},
            },
            "webhooks": {
                "admin": {
                    "gate_failed": _marker(prefix, "admin gate failed {{hook}} {{error}}"),
                },
            },
        }
    }


def install_synthetic_locale(
    monkeypatch: pytest.MonkeyPatch, tag: str, translations: dict[str, Any]
) -> None:
    """Merge a synthetic test-only locale over the real English catalogs."""
    base = copy.deepcopy(i18n._load_catalogs())
    base[tag] = copy.deepcopy(translations)
    monkeypatch.setattr(i18n, "_CATALOGS", base)


class FakeWizarr:
    def __init__(self) -> None:
        self.create_result: dict[str, Any] = {"id": 55, "code": "c55", "url": "/j/c55"}
        self.create_error: Exception | None = None
        self.create_calls: list[dict[str, Any]] = []
        self.invitations: list[dict[str, Any]] = []
        self.list_error: Exception | None = None
        self.deleted_invitations: list[Any] = []
        self.delete_invitation_error: Exception | None = None
        self.delete_invitation_errors: dict[Any, Exception] = {}
        self.deleted_users: list[Any] = []
        self.delete_user_error: Exception | None = None
        self.delete_user_errors: dict[Any, Exception] = {}
        self.expiry_calls: list[tuple[Any, str]] = []
        self.expiry_error: Exception | None = None
        self.resolve_map: dict[str, str] = {}
        self.resolve_error: Exception | None = None

    async def create_invitation(
        self,
        target: Any,
        *,
        expires_in_days: int | None = None,
        duration: str | None = None,
        label: str | None = None,
    ) -> dict[str, Any]:
        self.create_calls.append(
            {
                "target": target,
                "expires_in_days": expires_in_days,
                "duration": duration,
                "label": label,
            }
        )
        if self.create_error is not None:
            raise self.create_error
        return dict(self.create_result)

    async def list_invitations(self) -> list[dict[str, Any]]:
        if self.list_error is not None:
            raise self.list_error
        return list(self.invitations)

    async def delete_invitation(self, invitation_id: Any) -> None:
        self.deleted_invitations.append(invitation_id)
        if invitation_id in self.delete_invitation_errors:
            raise self.delete_invitation_errors[invitation_id]
        if self.delete_invitation_error is not None:
            raise self.delete_invitation_error

    async def delete_user(self, user_id: Any) -> None:
        self.deleted_users.append(user_id)
        if user_id in self.delete_user_errors:
            raise self.delete_user_errors[user_id]
        if self.delete_user_error is not None:
            raise self.delete_user_error

    async def update_user_expiry(self, wizarr_user_id: Any, expires_iso: str) -> None:
        self.expiry_calls.append((wizarr_user_id, expires_iso))
        if self.expiry_error is not None:
            raise self.expiry_error

    def full_invite_url(self, inv: dict[str, Any]) -> str:
        url = inv.get("url") or (f"/j/{inv['code']}" if inv.get("code") else "")
        if not url:
            raise ApiError(f"invitation has neither url nor code: {inv}")
        if url.startswith(("http://", "https://")):
            return url
        if not url.startswith("/"):
            url = "/" + url
        return "https://join.test" + url

    async def resolve_used_by(self, used_by: str) -> str:
        if self.resolve_error is not None:
            raise self.resolve_error
        return self.resolve_map.get(used_by, used_by)


class FakeJellyfin:
    def __init__(self) -> None:
        self.users: list[dict[str, Any]] = []
        self.find_error: Exception | None = None
        self.deleted: list[str] = []
        self.delete_user_error: Exception | None = None
        self.delete_user_errors: dict[str, Exception] = {}
        self.policies: dict[str, dict[str, Any]] = {}
        self.get_policy_error: Exception | None = None
        self.get_policy_errors: dict[str, Exception] = {}
        self.update_policy_error: Exception | None = None
        self.update_policy_errors: dict[str, Exception] = {}
        self.updated_policies: list[tuple[str, dict[str, Any]]] = []

    async def find_user(self, username: str) -> dict[str, Any] | None:
        if self.find_error is not None:
            raise self.find_error
        target = username.casefold()
        for user in self.users:
            if str(user.get("Name") or "").casefold() == target:
                return user
        return None

    async def delete_user(self, user_id: str) -> None:
        self.deleted.append(user_id)
        if user_id in self.delete_user_errors:
            raise self.delete_user_errors[user_id]
        if self.delete_user_error is not None:
            raise self.delete_user_error

    async def get_policy(self, user_id: str) -> dict[str, Any]:
        if user_id in self.get_policy_errors:
            raise self.get_policy_errors[user_id]
        if self.get_policy_error is not None:
            raise self.get_policy_error
        return dict(self.policies.get(user_id, {"IsDisabled": False}))

    async def update_policy(self, user_id: str, policy: dict[str, Any]) -> None:
        if user_id in self.update_policy_errors:
            raise self.update_policy_errors[user_id]
        if self.update_policy_error is not None:
            raise self.update_policy_error
        self.updated_policies.append((user_id, dict(policy)))
        self.policies[user_id] = dict(policy)


class FakeSeerr:
    def __init__(self) -> None:
        self.ensure_result: Any = {"id": 77, "username": "alice"}
        self.ensure_error: Exception | None = None
        self.ensure_calls: list[tuple[str, str]] = []
        self.find_map: dict[str, dict[str, Any]] = {}
        self.find_error: Exception | None = None
        self.find_errors: dict[str, Exception] = {}
        self.find_calls: list[str] = []
        self.deleted: list[str] = []
        self.delete_user_error: Exception | None = None
        self.delete_user_errors: dict[str, Exception] = {}

    async def ensure_user(self, jellyfin_user_id: str, username: str) -> dict[str, Any] | None:
        self.ensure_calls.append((jellyfin_user_id, username))
        if self.ensure_error is not None:
            raise self.ensure_error
        if callable(self.ensure_result):
            return self.ensure_result(jellyfin_user_id, username)
        return self.ensure_result

    async def find_user(self, user_id: Any) -> dict[str, Any] | None:
        key = str(user_id)
        self.find_calls.append(key)
        if key in self.find_errors:
            raise self.find_errors[key]
        if self.find_error is not None:
            raise self.find_error
        return self.find_map.get(key)

    async def delete_user(self, user_id: Any) -> None:
        key = str(user_id)
        self.deleted.append(key)
        if key in self.delete_user_errors:
            raise self.delete_user_errors[key]
        if self.delete_user_error is not None:
            raise self.delete_user_error


class FakeQuestorr:
    def __init__(self) -> None:
        self.mappings: list[dict[str, Any]] = []
        self.upsert_error: Exception | None = None
        self.deleted: list[str] = []
        self.delete_error: Exception | None = None
        self.delete_errors: dict[str, Exception] = {}
        self.seerr_users_result: list[dict[str, Any]] = []
        self.seerr_users_error: Exception | None = None

    async def upsert_mapping(self, mapping: dict[str, Any]) -> None:
        self.mappings.append(mapping)
        if self.upsert_error is not None:
            raise self.upsert_error

    async def delete_mapping(self, discord_user_id: str) -> None:
        self.deleted.append(discord_user_id)
        if discord_user_id in self.delete_errors:
            raise self.delete_errors[discord_user_id]
        if self.delete_error is not None:
            raise self.delete_error

    async def seerr_users(self) -> list[dict[str, Any]]:
        if self.seerr_users_error is not None:
            raise self.seerr_users_error
        return list(self.seerr_users_result)


class FakeDeliveryClient:
    def __init__(self, responses: list[DeliveryResponse] | None = None) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict[str, Any]] = []

    async def send(
        self,
        hook: HookSpec,
        body: str,
        *,
        event_id: str,
        delivery_id: str,
        attempt: int,
        event_type: str = "",
    ) -> DeliveryResponse:
        self.calls.append(
            {
                "hook": hook,
                "body": body,
                "event_id": event_id,
                "delivery_id": delivery_id,
                "attempt": attempt,
                "event_type": event_type,
            }
        )
        if self.responses:
            return self.responses.pop(0)
        return DeliveryResponse(ok=True, status=200, text="{}", error=None)


def make_webhooks(
    repo: Repository,
    notifier: FakeNotifier,
    clock: FakeClock,
    hooks: list[HookSpec] | None = None,
    responses: list[DeliveryResponse] | None = None,
) -> tuple[WebhookService, FakeDeliveryClient]:
    client = FakeDeliveryClient(responses)
    return WebhookService(repo, hooks or [], client, notifier, clock), client


def make_onboarding(
    settings: Settings,
    repo: Repository,
    notifier: FakeNotifier,
    clock: FakeClock,
    fakes: SimpleNamespace,
    webhooks: WebhookService,
) -> OnboardingService:
    return OnboardingService(
        settings,
        repo,
        fakes.wizarr,
        fakes.jellyfin,
        fakes.seerr,
        fakes.questorr,
        notifier,
        clock,
        webhooks,
    )


async def _events(repo: Repository) -> list[dict[str, Any]]:
    async with repo.read() as conn:
        cursor = await conn.execute(
            "SELECT id, type, discord_user_id, payload, created_at FROM events ORDER BY rowid"
        )
        rows = await cursor.fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["data"] = json.loads(item["payload"])
        out.append(item)
    return out


def _gate_hook(gate_failure: str = "block") -> HookSpec:
    return HookSpec(
        name="vpn-onboard",
        url="https://n8n.test/hook",
        events=frozenset({"onboarding.requested"}),
        gate=True,
        gate_failure=gate_failure,
        retries=0,
    )


@pytest.fixture
def fakes() -> SimpleNamespace:
    return SimpleNamespace(
        wizarr=FakeWizarr(),
        jellyfin=FakeJellyfin(),
        seerr=FakeSeerr(),
        questorr=FakeQuestorr(),
    )


@pytest.fixture
def webhooks(repository, fake_notifier, fake_clock):
    service, _client = make_webhooks(repository, fake_notifier, fake_clock)
    return service


@pytest.fixture
def onboarding(settings, repository, fake_notifier, fake_clock, fakes, webhooks):
    return make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, webhooks)


async def test_invite_dm_text_and_event_data(settings, onboarding) -> None:
    target = make_target(roles=(1, 2))
    text = onboarding.invite_dm_text(
        target,
        "https://join.test/j/c55",
        RelayContent(dm_message="Open WireGuard and import the profile."),
        guestpass_seconds=5400,
        expires_days=7,
    )
    assert text.startswith("Open WireGuard and import the profile.")
    assert text.index("Open WireGuard") < text.index("https://join.test/j/c55")
    assert "1h 30m" in text
    assert "clock starts when you redeem this link" in text
    assert "7 day(s)" in text

    plain = onboarding.invite_dm_text(make_target(), "https://join.test/j/x")
    assert "expires in 1 day(s)" in plain
    assert "guest pass" not in plain

    data = onboarding.onboarding_event_data(
        target, "guestpass", guestpass_duration=timedelta(minutes=90)
    )
    assert data == {
        "discord": {
            "id": "123",
            "username": "alice",
            "display_name": "Alice",
            "roles": ["1", "2"],
        },
        "guild_id": str(settings.guild_id),
        "source": "guestpass",
        "guestpass": True,
        "duration_seconds": 5400,
    }
    normal = onboarding.onboarding_event_data(target, "auto")
    assert normal["guestpass"] is False
    assert normal["duration_seconds"] is None


async def test_handle_invite_admin_gate_block_returns_failure(
    settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    hooks, _client = make_webhooks(
        repository,
        fake_notifier,
        fake_clock,
        hooks=[_gate_hook(gate_failure="block")],
        responses=[DeliveryResponse(ok=False, status=500, text="", error="HTTP 500: down")],
    )
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result = await service.handle_invite(make_target(), admin_mode=True, is_admin=True)
    assert result.ok is False
    assert result.summary == "onboarding gate blocked"
    assert result.user_facing == (
        "Onboarding is temporarily unavailable — an admin has been notified."
    )
    assert "Invite sent" not in result.user_facing
    assert fakes.wizarr.create_calls == []
    assert not any("Admin invite sent" in m for m in fake_notifier.admin_messages)
    assert any("Onboarding gate 'vpn-onboard' failed" in m for m in fake_notifier.admin_messages)
    assert [e["type"] for e in await _events(repository)] == ["onboarding.requested"]


async def test_invite_dm_text_single_use_when_no_expiry(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(wizarr_expires_days=None)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    text = service.invite_dm_text(make_target(), "https://join.test/j/x")
    assert "This link is single-use." in text


async def test_issue_invite_success_stores_state_and_emits(
    settings, repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    target = make_target()
    result, relay = await onboarding.issue_invite(target, source="command")

    assert result.ok is True
    assert result.user_facing == "Sent! Check your DMs for your personal invite link."
    assert relay == RelayContent()
    assert len(fakes.wizarr.create_calls) == 1
    call = fakes.wizarr.create_calls[0]
    assert call["target"] is target
    assert call["expires_in_days"] == settings.wizarr_expires_days
    assert call["duration"] == settings.wizarr_duration
    assert call["label"] is None

    assert len(fake_notifier.dms) == 1
    dm = fake_notifier.dms[0]
    assert dm["discord_id"] == "123"
    assert "https://join.test/j/c55" in dm["text"]
    assert dm["files"] == []

    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "pending"
    assert user["source"] == "command"
    assert user["discord_username"] == "alice"
    inv = await repository.get_invitation("123")
    assert inv is not None
    assert inv["wizarr_invite_id"] == "55"
    assert inv["invite_code"] == "c55"
    assert inv["invite_url"] == "https://join.test/j/c55"
    assert inv["status"] == "pending"
    assert inv["source"] == "command"
    assert inv["is_guestpass"] == 0
    assert inv["created_at"] == fake_clock.iso()

    events = await _events(repository)
    assert [e["type"] for e in events] == ["invite.created"]
    event = events[0]
    assert event["data"]["discord"] == {
        "id": "123",
        "username": "alice",
        "display_name": "Alice",
        "roles": [],
    }
    assert event["data"]["invite_id"] == "55"
    assert event["data"]["invite_code"] == "c55"
    assert event["data"]["invite_url"] == "https://join.test/j/c55"
    assert event["data"]["source"] == "command"


async def test_issue_invite_dm_failure_cleans_up(
    repository, fake_notifier, fakes, onboarding
) -> None:
    fake_notifier.dm_result = False
    with pytest.raises(DmFailed):
        await onboarding.issue_invite(make_target(), source="command")
    assert fakes.wizarr.deleted_invitations == [55]
    assert await repository.get_user("123") is None
    assert await repository.get_invitation("123") is None
    assert await _events(repository) == []

    # Cleanup failure still raises DmFailed and leaves no state.
    fakes2 = SimpleNamespace(
        wizarr=FakeWizarr(),
        jellyfin=FakeJellyfin(),
        seerr=FakeSeerr(),
        questorr=FakeQuestorr(),
    )
    fakes2.wizarr.delete_invitation_error = ApiError("cleanup failed", status=500)
    service2 = make_onboarding(
        onboarding.settings,
        repository,
        fake_notifier,
        onboarding.clock,
        fakes2,
        onboarding.webhooks,
    )
    with pytest.raises(DmFailed):
        await service2.issue_invite(make_target(), source="auto")
    assert await repository.get_user("123") is None


async def test_issue_invite_wizarr_failure_propagates(
    repository, fake_notifier, fakes, onboarding
) -> None:
    fakes.wizarr.create_error = ApiError("wizarr down", status=500)
    with pytest.raises(ApiError, match="wizarr down"):
        await onboarding.issue_invite(make_target(), source="command")
    assert fake_notifier.dms == []
    assert await repository.get_user("123") is None


async def test_issue_invite_gate_block(
    repository, fake_notifier, fake_clock, fakes, settings
) -> None:
    hooks, _client = make_webhooks(
        repository,
        fake_notifier,
        fake_clock,
        hooks=[_gate_hook(gate_failure="block")],
        responses=[DeliveryResponse(ok=False, status=500, text="", error="HTTP 500: down")],
    )
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result, relay = await service.issue_invite(make_target(), source="command")
    assert result.ok is False
    assert result.summary == "onboarding gate blocked"
    assert result.user_facing == (
        "Onboarding is temporarily unavailable — an admin has been notified."
    )
    assert relay == RelayContent()
    assert fakes.wizarr.create_calls == []
    assert await repository.get_user("123") is None
    assert len(fake_notifier.admin_messages) == 1
    assert "Onboarding gate 'vpn-onboard' failed" in fake_notifier.admin_messages[0]
    assert [e["type"] for e in await _events(repository)] == ["onboarding.requested"]


async def test_issue_invite_gate_continue_proceeds(
    repository, fake_notifier, fake_clock, fakes, settings
) -> None:
    hooks, _client = make_webhooks(
        repository,
        fake_notifier,
        fake_clock,
        hooks=[_gate_hook(gate_failure="continue")],
        responses=[DeliveryResponse(ok=False, status=500, text="", error="HTTP 500: down")],
    )
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result, relay = await service.issue_invite(make_target(), source="auto")
    assert result.ok is True
    assert relay == RelayContent()
    assert len(fakes.wizarr.create_calls) == 1
    assert fake_notifier.admin_messages == []
    assert await repository.get_user("123") is not None


async def test_issue_invite_gate_relay_included_in_dm(
    repository, fake_notifier, fake_clock, fakes, settings
) -> None:
    file_bytes = b"client-config"
    relay_payload = {
        "dm_message": "Open WireGuard, import the attached profile.",
        "dm_files": [
            {
                "filename": "usherr.conf",
                "content_base64": base64.b64encode(file_bytes).decode("ascii"),
            }
        ],
    }
    hooks, client = make_webhooks(
        repository,
        fake_notifier,
        fake_clock,
        hooks=[_gate_hook()],
        responses=[
            DeliveryResponse(ok=True, status=200, text=json.dumps(relay_payload), error=None)
        ],
    )
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result, relay = await service.issue_invite(make_target(), source="command")
    assert result.ok is True
    assert relay.dm_message == relay_payload["dm_message"]
    assert relay.dm_files == (RelayFile(filename="usherr.conf", content=file_bytes),)
    dm = fake_notifier.dms[0]
    assert dm["text"].startswith(relay_payload["dm_message"])
    assert "https://join.test/j/c55" in dm["text"]
    assert dm["files"] == [RelayFile(filename="usherr.conf", content=file_bytes)]
    assert client.calls[0]["event_id"].startswith("evt_")
    assert [e["type"] for e in await _events(repository)] == [
        "onboarding.requested",
        "invite.created",
    ]


@pytest.mark.parametrize(
    ("duration", "expected_days", "expected_expires"),
    [
        (timedelta(minutes=1), 1, 1),
        (timedelta(hours=12), 1, 1),
        (timedelta(days=7), 7, 7),
        (timedelta(days=8), 8, 30),
        (timedelta(days=30), 30, 30),
        (timedelta(days=31), 31, 1),
    ],
)
async def test_issue_invite_guestpass_scoped_wizarr_params(
    repository,
    fake_notifier,
    fake_clock,
    fakes,
    onboarding,
    duration: timedelta,
    expected_days: int,
    expected_expires: int,
) -> None:
    result, _relay = await onboarding.issue_invite(
        make_target(), source="guestpass", guestpass_duration=duration
    )
    assert result.ok is True
    call = fakes.wizarr.create_calls[0]
    assert call["expires_in_days"] == expected_expires
    assert call["duration"] == str(expected_days)
    assert call["duration"] != "unlimited"
    assert call["label"] == "guestpass:123 (alice)"
    inv = await repository.get_invitation("123")
    assert inv is not None
    assert inv["is_guestpass"] == 1
    assert inv["label"] == "guestpass:123 (alice)"
    assert inv["source"] == "guestpass"


@pytest.mark.parametrize(
    ("kwargs", "expected_fragment"),
    [
        ({"self_serve": False}, "Self-serve invites are disabled — ask an admin."),
        ({"invites_channel_id": 555}, "Please use `/invite` in <#555>."),
        (
            {"allowed_role_ids": frozenset({9})},
            "You don't have the role required to request an invite.",
        ),
    ],
)
async def test_handle_invite_self_serve_gates(
    make_settings,
    repository,
    fake_notifier,
    fake_clock,
    fakes,
    kwargs,
    expected_fragment,
) -> None:
    settings = make_settings(**kwargs)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result = await service.handle_invite(
        make_target(roles=(1,)),
        admin_mode=False,
        is_admin=False,
        channel_id=123,
    )
    assert result.ok is False
    assert result.user_facing == expected_fragment
    assert fakes.wizarr.create_calls == []


async def test_handle_invite_self_serve_success_after_gates(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(invites_channel_id=555, allowed_role_ids=frozenset({9}))
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result = await service.handle_invite(
        make_target(roles=(9,)), admin_mode=False, is_admin=False, channel_id=555
    )
    assert result.ok is True
    assert result.user_facing == "Sent! Check your DMs for your personal invite link."
    assert len(fakes.wizarr.create_calls) == 1
    inv = await repository.get_invitation("123")
    assert inv is not None and inv["source"] == "command"


async def test_handle_invite_blocklisted_and_admin_guards(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(make_settings(), repository, fake_notifier, fake_clock, fakes, hooks)
    denied = await service.handle_invite(make_target(), admin_mode=True, is_admin=False)
    assert denied.ok is False
    assert "Manage Server permission" in denied.user_facing

    bot = await service.handle_invite(make_target(is_bot=True), admin_mode=True, is_admin=True)
    assert bot.ok is False and bot.user_facing == "That's a bot account."

    outside = await service.handle_invite(
        make_target(in_guild=False), admin_mode=True, is_admin=True
    )
    assert outside.ok is False
    assert outside.user_facing == "That user is not in this server."

    await repository.add_blocklist("123", "alice", "spam", "admin", "2026-01-01T00:00:00+00:00")
    blocked_admin = await service.handle_invite(make_target(), admin_mode=True, is_admin=True)
    assert blocked_admin.ok is False
    assert blocked_admin.user_facing == "User is blocklisted; run /unblock first."
    blocked_self = await service.handle_invite(make_target(), admin_mode=False, is_admin=False)
    assert blocked_self.ok is False
    assert "blocklisted" in blocked_self.user_facing
    assert fakes.wizarr.create_calls == []


async def test_handle_invite_admin_mode_bypasses_self_serve_restrictions(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(
        self_serve=False,
        invites_channel_id=555,
        allowed_role_ids=frozenset({9}),
    )
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result = await service.handle_invite(
        make_target(), admin_mode=True, is_admin=True, channel_id=None
    )
    assert result.ok is True
    assert result.user_facing == "Invite sent to alice via DM."
    inv = await repository.get_invitation("123")
    assert inv is not None and inv["source"] == "admin"
    user = await repository.get_user("123")
    assert user is not None and user["source"] == "admin"
    assert any("Admin invite sent to <@123>" in m for m in fake_notifier.admin_messages)


async def test_handle_invite_mapped_and_used_states(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    await repository.upsert_user(discord_user_id="123", status="mapped")
    mapped_self = await onboarding.handle_invite(make_target(), admin_mode=False, is_admin=False)
    assert mapped_self.ok is True
    assert "You're already set up and linked to Seerr" in mapped_self.user_facing
    mapped_admin = await onboarding.handle_invite(make_target(), admin_mode=True, is_admin=True)
    assert "already set up and linked to Seerr" in mapped_admin.user_facing

    await repository.upsert_user(discord_user_id="123", status="used")
    used_self = await onboarding.handle_invite(make_target(), admin_mode=False, is_admin=False)
    assert used_self.ok is True
    assert "Your invite was already used" in used_self.user_facing
    used_admin = await onboarding.handle_invite(make_target(), admin_mode=True, is_admin=True)
    assert "already used their invite" in used_admin.user_facing
    assert fakes.wizarr.create_calls == []


async def _seed_pending_invite(
    repository: Repository,
    *,
    uid: str = "123",
    invite_id: Any = "55",
    code: str = "c55",
    status: str = "pending",
    user_status: str = "pending",
    used_by: str | None = None,
) -> dict[str, Any]:
    await repository.upsert_user(
        discord_user_id=uid,
        discord_username="alice",
        discord_display_name="Alice",
        status=user_status,
        source="command",
    )
    return await repository.create_invitation(
        discord_user_id=uid,
        wizarr_invite_id=invite_id,
        invite_code=code,
        invite_url=f"https://join.test/j/{code}",
        status=status,
        source="command",
        used_by=used_by,
        used_at="2026-01-01T00:00:00+00:00" if status == "used" else None,
    )


async def test_handle_invite_pending_resend_and_failures(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    settings = make_settings()
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await _seed_pending_invite(repository)
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "url": "/j/c55", "status": "pending"}]
    result = await service.handle_invite(make_target(), admin_mode=False, is_admin=False)
    assert result.ok is True
    assert result.user_facing == "I re-sent your invite link via DM."
    assert fake_notifier.dms[-1]["discord_id"] == "123"
    assert "https://join.test/j/c55" in fake_notifier.dms[-1]["text"]

    admin_result = await service.handle_invite(make_target(), admin_mode=True, is_admin=True)
    assert admin_result.ok is True
    assert admin_result.user_facing == "Invite re-sent to alice via DM."
    assert any("Admin re-sent invite to <@123>" in m for m in fake_notifier.admin_messages)

    fake_notifier.dm_result = False
    self_fail = await service.handle_invite(make_target(), admin_mode=False, is_admin=False)
    assert self_fail.ok is False
    assert self_fail.user_facing.startswith("I couldn't DM you")
    admin_fail = await service.handle_invite(make_target(), admin_mode=True, is_admin=True)
    assert admin_fail.ok is False
    assert admin_fail.user_facing == "Couldn't DM alice — they may have DMs closed."
    assert any("Admin invite for <@123>" in m for m in fake_notifier.admin_messages)


async def test_handle_invite_pending_live_used_marks_and_emits(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    inv = await _seed_pending_invite(repository)
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "status": "used", "used_by": "<User 6>"}]
    result = await onboarding.handle_invite(make_target(), admin_mode=False, is_admin=False)
    assert result.ok is True
    assert "already used your invite" in result.user_facing
    row = await repository.get_invitation_by_id(inv["id"])
    assert row is not None
    assert row["status"] == "used"
    assert row["used_by"] == "<User 6>"
    assert row["used_at"] == fake_clock.iso()
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "used"
    events = await _events(repository)
    assert [e["type"] for e in events] == ["invite.redeemed"]
    assert events[0]["data"]["used_by"] == "<User 6>"
    assert events[0]["data"]["invite_id"] == "55"


async def test_handle_invite_pending_expired_or_gone_issues_fresh(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    old_inv = await _seed_pending_invite(repository)
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "status": "expired"}]
    result = await onboarding.handle_invite(make_target(), admin_mode=False, is_admin=False)
    assert result.ok is True
    assert len(fakes.wizarr.create_calls) == 1
    old_row = await repository.get_invitation_by_id(old_inv["id"])
    assert old_row is not None and old_row["status"] == "deleted"
    new_inv = await repository.get_invitation("123")
    assert new_inv is not None and new_inv["status"] == "pending"
    assert fake_notifier.dms[-1]["discord_id"] == "123"


async def test_handle_invite_issue_failures_messages(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    fakes.wizarr.create_error = ApiError("wizarr down", status=500)
    failed = await onboarding.handle_invite(make_target(), admin_mode=False, is_admin=False)
    assert failed.ok is False
    assert failed.user_facing == (
        "Couldn't create an invite right now — an admin has been notified."
    )
    assert any("failed at Wizarr" in m for m in fake_notifier.admin_messages)

    fakes2 = SimpleNamespace(
        wizarr=FakeWizarr(),
        jellyfin=FakeJellyfin(),
        seerr=FakeSeerr(),
        questorr=FakeQuestorr(),
    )
    hooks2, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service2 = make_onboarding(
        onboarding.settings, repository, fake_notifier, fake_clock, fakes2, hooks2
    )
    fake_notifier.dm_result = False
    dm_fail_self = await service2.handle_invite(make_target(), admin_mode=False, is_admin=False)
    assert dm_fail_self.ok is False
    assert dm_fail_self.user_facing == (
        "I couldn't DM you — enable DMs from this server and run `/invite` again."
    )
    dm_fail_admin = await service2.handle_invite(make_target(), admin_mode=True, is_admin=True)
    assert dm_fail_admin.ok is False
    assert "Couldn't DM alice" in dm_fail_admin.user_facing


async def test_get_live_invitation_matches_id_then_code_and_handles_error(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    fakes.wizarr.invitations = [
        {"id": 10, "code": "code10", "status": "pending"},
        {"id": 55, "code": "c55", "status": "used"},
    ]
    assert (await onboarding.get_live_invitation(55, "other"))["id"] == 55
    assert (await onboarding.get_live_invitation(999, "c55"))["id"] == 55
    assert await onboarding.get_live_invitation(999, "nope") is None
    fakes.wizarr.list_error = ApiError("list failed", status=500)
    assert await onboarding.get_live_invitation(55, "c55") is None


async def test_poll_invitations_empty_and_list_error(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    await onboarding.poll_invitations()
    assert fakes.wizarr.create_calls == []
    fakes.wizarr.list_error = ApiError("list failed", status=500)
    await _seed_pending_invite(repository)
    await onboarding.poll_invitations()
    inv = await repository.get_invitation("123")
    assert inv is not None and inv["status"] == "pending"


async def test_poll_invitations_expired_transition(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    inv = await _seed_pending_invite(repository)
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "status": "expired"}]
    await onboarding.poll_invitations()
    row = await repository.get_invitation_by_id(inv["id"])
    assert row is not None and row["status"] == "expired"
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "expired"
    assert await _events(repository) == []


async def test_poll_invitations_used_provisions_and_maps(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    await _seed_pending_invite(repository)
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "status": "used", "used_by": "alice"}]
    fakes.jellyfin.users = [{"Id": "jf-1", "Name": "alice"}]
    await onboarding.poll_invitations()

    inv = await repository.get_invitation("123")
    assert inv is not None
    assert inv["status"] == "used"
    assert inv["used_by"] == "alice"
    assert inv["used_at"] == fake_clock.iso()
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "mapped"
    assert user["jellyfin_user_id"] == "jf-1"
    assert user["jellyfin_username"] == "alice"
    assert user["seerr_user_id"] == "77"
    assert user["mapped_at"] == fake_clock.iso()
    assert user["error"] is None
    assert user["error_count"] == 0
    assert user["channel_hidden"] is None
    assert user["role_swapped"] is None
    assert fake_notifier.hidden == []
    assert fake_notifier.swapped == []
    assert fakes.seerr.ensure_calls == [("jf-1", "alice")]
    assert fakes.questorr.mappings == [
        {
            "discordUserId": "123",
            "seerrUserId": "77",
            "discordUsername": "alice",
            "discordDisplayName": "Alice",
            "seerrUsername": "alice",
            "seerrDisplayName": "alice",
        }
    ]
    assert any("You're all set!" in dm["text"] for dm in fake_notifier.dms)
    assert any("Mapped" in msg for msg in fake_notifier.admin_messages)
    events = await _events(repository)
    assert [e["type"] for e in events] == ["invite.redeemed", "user.mapped"]
    assert events[0]["data"]["used_by"] == "alice"
    assert events[1]["data"] == {
        "discord": {
            "id": "123",
            "username": "alice",
            "display_name": "Alice",
            "roles": [],
        },
        "jellyfin_user_id": "jf-1",
        "jellyfin_username": "alice",
        "seerr_user_id": "77",
    }


async def test_poll_invitations_matches_by_code_and_used_row_retry(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    await _seed_pending_invite(repository, invite_id=None, code="c55")
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "status": "used", "used_by": "alice"}]
    fakes.jellyfin.users = [{"Id": "jf-1", "Name": "alice"}]
    await onboarding.poll_invitations()
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "mapped"

    # A row already in 'used' is re-provisioned on later polls.
    uid2 = "456"
    await repository.upsert_user(
        discord_user_id=uid2,
        discord_username="bob",
        discord_display_name="Bob",
        status="used",
        source="auto",
    )
    await repository.create_invitation(
        discord_user_id=uid2,
        wizarr_invite_id="56",
        invite_code="c56",
        status="used",
        source="auto",
        used_by="bob",
        used_at="2026-01-01T00:00:00+00:00",
    )
    fakes.wizarr.invitations.append({"id": 56, "code": "c56", "status": "used", "used_by": "bob"})
    fakes.jellyfin.users.append({"Id": "jf-2", "Name": "bob"})
    fakes.seerr.ensure_result = {"id": 78, "username": "bob"}
    await onboarding.poll_invitations()
    bob = await repository.get_user(uid2)
    assert bob is not None and bob["status"] == "mapped"
    assert bob["seerr_user_id"] == "78"


async def test_poll_invitations_used_missing_used_by_waits(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    inv = await _seed_pending_invite(repository)
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "status": "used"}]
    await onboarding.poll_invitations()
    row = await repository.get_invitation_by_id(inv["id"])
    assert row is not None and row["status"] == "used"
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "used"
    assert user["error_count"] == 0
    assert fakes.questorr.mappings == []


async def test_provision_resolves_used_by_object_and_resets_errors(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    inv = await _seed_pending_invite(
        repository, status="used", user_status="used", used_by="<User 6>"
    )
    user = await repository.get_user("123")
    assert user is not None
    await repository.upsert_user(
        discord_user_id="123",
        error="old error",
        error_count=2,
        admin_notified=True,
    )
    fakes.wizarr.resolve_map["<User 6>"] = "alice"
    fakes.jellyfin.users = [{"Id": "jf-1", "Name": "alice"}]
    await onboarding.provision(inv, "<User 6>")
    row = await repository.get_invitation_by_id(inv["id"])
    assert row is not None
    assert row["used_by"] == "alice"
    mapped = await repository.get_user("123")
    assert mapped is not None
    assert mapped["status"] == "mapped"
    assert mapped["error"] is None
    assert mapped["error_count"] == 0
    assert mapped["admin_notified"] == 0


async def test_provision_legacy_hide_compat_path(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(
        hide_invite_channel=True,
        invites_channel_id=222,
        legacy_hide_channels=(222,),
        onboarding_role_id=333,
        member_role_id=444,
    )
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    inv = await _seed_pending_invite(repository, status="used", user_status="used")
    fakes.jellyfin.users = [{"Id": "jf-1", "Name": "alice"}]
    await service.provision(inv, "alice")
    user = await repository.get_user("123")
    assert user is not None
    assert user["role_swapped"] is None
    assert user["channel_hidden"] == 1
    assert fake_notifier.swapped == []
    assert "123" in fake_notifier.hidden


async def test_provision_role_swap_failure_persists_false(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(onboarding_role_id=333, member_role_id=444)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    fake_notifier.swap_result = False
    inv = await _seed_pending_invite(repository, status="used", user_status="used")
    fakes.jellyfin.users = [{"Id": "jf-1", "Name": "alice"}]
    await service.provision(inv, "alice")
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "mapped"
    assert user["role_swapped"] == 0


async def test_provision_guestpass_pending_to_active_starts_clock(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    inv = await _seed_pending_invite(repository, status="used", user_status="used")
    await repository.upsert_active_guestpass(
        discord_user_id="123",
        duration_seconds=3600,
        action="disable",
        status="pending_redemption",
        created_by="admin",
    )
    fakes.jellyfin.users = [{"Id": "jf-1", "Name": "alice"}]
    await onboarding.provision(inv, "alice")
    gp = await repository.get_active_guestpass("123")
    assert gp is not None
    assert gp["status"] == "active"
    assert gp["jellyfin_user_id"] == "jf-1"
    expected_expiry = (fake_clock.now() + timedelta(seconds=3600)).isoformat(timespec="seconds")
    assert gp["expires_at"] == expected_expiry
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.guestpass.granted", "user.mapped"]
    assert events[0]["data"] == {
        "discord": {
            "id": "123",
            "username": "alice",
            "display_name": "Alice",
            "roles": [],
        },
        "jellyfin_user_id": "jf-1",
        "expires_at": expected_expiry,
        "action": "disable",
    }


async def test_provision_error_counter_and_admin_notify_once(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    inv = await _seed_pending_invite(repository, status="used", user_status="used")
    fakes.jellyfin.users = []
    for _ in range(4):
        await onboarding.provision(inv, "alice")
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "used"
    assert user["error_count"] == 4
    assert user["admin_notified"] == 1
    assert "ApiError" in (user["error"] or "")
    assert "not found" in (user["error"] or "")
    relevant = [m for m in fake_notifier.admin_messages if "Linking failed" in m]
    assert len(relevant) == 1
    assert "Linking failed 3x" in relevant[0]
    assert fake_notifier.dms == []


async def test_provision_seerr_missing_and_questorr_error_count(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    inv = await _seed_pending_invite(repository, status="used", user_status="used")
    fakes.jellyfin.users = [{"Id": "jf-1", "Name": "alice"}]
    fakes.seerr.ensure_result = None
    await onboarding.provision(inv, "alice")
    user = await repository.get_user("123")
    assert user is not None and user["error_count"] == 1
    assert "Seerr user" in (user["error"] or "")

    fakes.seerr.ensure_result = {"id": 77, "username": "alice"}
    fakes.questorr.upsert_error = ApiError("questorr down", status=500)
    await onboarding.provision(inv, "alice")
    user = await repository.get_user("123")
    assert user is not None and user["error_count"] == 2
    assert "questorr down" in (user["error"] or "")


async def test_link_existing_success(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(
        hide_invite_channel=True,
        invites_channel_id=222,
        legacy_hide_channels=(222,),
        onboarding_role_id=333,
        member_role_id=444,
    )
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    old_inv = await _seed_pending_invite(repository)
    fakes.questorr.seerr_users_result = [
        {
            "id": 7,
            "username": "alice-seerr",
            "displayName": "Alice Seerr",
            "email": "alice@example.test",
        }
    ]
    result = await service.link_existing(make_target(), "alice@example.test", actor="admin#1")
    assert result.ok is True
    assert result.user_facing.startswith("Linked Alice to Seerr user **Alice Seerr** (#7).")
    assert "hidden from them" in result.user_facing
    assert fakes.questorr.mappings == [
        {
            "discordUserId": "123",
            "seerrUserId": "7",
            "discordUsername": "alice",
            "discordDisplayName": "Alice",
            "seerrUsername": "alice-seerr",
            "seerrDisplayName": "Alice Seerr",
        }
    ]
    assert fakes.wizarr.deleted_invitations == ["55"]
    old_row = await repository.get_invitation_by_id(old_inv["id"])
    assert old_row is not None and old_row["status"] == "deleted"
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "mapped"
    assert user["source"] == "manual"
    assert user["seerr_user_id"] == "7"
    assert user["mapped_at"] == fake_clock.iso()
    assert user["channel_hidden"] == 1
    assert user["role_swapped"] is None
    assert "123" in fake_notifier.hidden
    assert fake_notifier.swapped == []
    assert any("You're all set!" in dm["text"] for dm in fake_notifier.dms)
    assert any(
        "Manually linked" in msg and "admin#1" in msg for msg in fake_notifier.admin_messages
    )
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.mapped"]
    assert events[0]["data"]["seerr_user_id"] == "7"


async def test_link_existing_role_swap_only_skips_legacy_hide(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(onboarding_role_id=333, member_role_id=444)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    fakes.questorr.seerr_users_result = [{"id": 7, "username": "alice"}]
    result = await service.link_existing(make_target(), "7")
    assert result.ok is True
    assert "hidden from them" not in result.user_facing
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "mapped"
    assert user["role_swapped"] == 1
    assert user["channel_hidden"] is None
    assert "123" in fake_notifier.swapped
    assert fake_notifier.hidden == []


async def test_link_existing_matches_and_errors(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    bot = await onboarding.link_existing(make_target(is_bot=True), "alice")
    assert bot.ok is False and bot.user_facing == "That's a bot account."
    outside = await onboarding.link_existing(make_target(in_guild=False), "alice")
    assert outside.ok is False
    assert outside.user_facing == "That member is not in this server."

    fakes.questorr.seerr_users_result = []
    none = await onboarding.link_existing(make_target(), "nobody")
    assert none.ok is False
    assert "No Seerr user matches `nobody`" in none.user_facing

    fakes.questorr.seerr_users_result = [
        {"id": 1, "username": "alice", "displayName": "Alice One"},
        {"id": 2, "username": "alice", "displayName": "Alice Two"},
    ]
    multi = await onboarding.link_existing(make_target(), "alice")
    assert multi.ok is False
    assert "Multiple Seerr users match `alice`" in multi.user_facing
    assert "Alice One (#1)" in multi.user_facing
    assert fakes.questorr.mappings == []

    fakes.questorr.seerr_users_error = ApiError("questorr down", status=500)
    errored = await onboarding.link_existing(make_target(), "alice")
    assert errored.ok is False
    assert "Could not read Seerr users from Questorr" in errored.user_facing

    fakes.questorr.seerr_users_error = None
    fakes.questorr.seerr_users_result = [{"id": 1, "username": "alice"}]
    fakes.questorr.upsert_error = ApiError("rejected", status=400)
    rejected = await onboarding.link_existing(make_target(), "alice")
    assert rejected.ok is False
    assert rejected.user_facing == "Questorr rejected the mapping: rejected"


async def test_link_existing_tolerates_missing_invite_and_hide_failure(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(
        hide_invite_channel=True,
        invites_channel_id=222,
        legacy_hide_channels=(222,),
    )
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await _seed_pending_invite(repository)
    fakes.wizarr.delete_invitation_error = ApiError("gone", status=404)
    fakes.questorr.seerr_users_result = [{"id": 7, "username": "alice"}]
    fake_notifier.hide_result = False
    result = await service.link_existing(make_target(), "7")
    assert result.ok is True
    assert "Couldn't hide the invites channel" in result.user_facing
    user = await repository.get_user("123")
    assert user is not None
    assert user["channel_hidden"] == 0
    assert user["role_swapped"] is None


async def test_backfill_hidden_channels(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(
        hide_invite_channel=True,
        invites_channel_id=222,
        legacy_hide_channels=(222,),
    )
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await repository.upsert_user(discord_user_id="1", status="mapped", channel_hidden=None)
    await repository.upsert_user(discord_user_id="2", status="mapped", channel_hidden=True)
    await repository.upsert_user(discord_user_id="3", status="mapped", channel_hidden=False)
    await repository.upsert_user(discord_user_id="4", status="pending")

    await service.backfill_hidden_channels()
    assert set(fake_notifier.hidden) == {"1", "3"}
    assert (await repository.get_user("1"))["channel_hidden"] == 1
    assert (await repository.get_user("3"))["channel_hidden"] == 1
    assert (await repository.get_user("4"))["channel_hidden"] is None

    # Disabled hiding is a no-op.
    settings2 = make_settings(
        hide_invite_channel=False,
        invites_channel_id=222,
        legacy_hide_channels=(222,),
    )
    hooks2, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service2 = make_onboarding(settings2, repository, fake_notifier, fake_clock, fakes, hooks2)
    before = list(fake_notifier.hidden)
    await service2.backfill_hidden_channels()
    assert fake_notifier.hidden == before


async def test_backfill_role_swaps(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(onboarding_role_id=333, member_role_id=444)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await repository.upsert_user(discord_user_id="1", status="mapped", role_swapped=None)
    await repository.upsert_user(discord_user_id="2", status="mapped", role_swapped=True)
    await repository.upsert_user(discord_user_id="3", status="mapped", role_swapped=False)
    await repository.upsert_user(discord_user_id="4", status="pending")

    await service.backfill_role_swaps()
    assert set(fake_notifier.swapped) == {"1", "3"}
    assert (await repository.get_user("1"))["role_swapped"] == 1
    assert (await repository.get_user("2"))["role_swapped"] == 1
    assert (await repository.get_user("3"))["role_swapped"] == 1
    assert (await repository.get_user("4"))["role_swapped"] is None

    # A failed swap is persisted and retried on the next backfill.
    fake_notifier.swap_result = False
    await repository.upsert_user(discord_user_id="5", status="mapped", role_swapped=None)
    await service.backfill_role_swaps()
    assert (await repository.get_user("5"))["role_swapped"] == 0
    assert fake_notifier.swap_result is False

    # Legacy compat or missing member role must not touch roles at all.
    legacy_settings = make_settings(
        onboarding_role_id=333,
        legacy_hide_channels=(222,),
    )
    hooks3, _ = make_webhooks(repository, fake_notifier, fake_clock)
    legacy_service = make_onboarding(
        legacy_settings, repository, fake_notifier, fake_clock, fakes, hooks3
    )
    await repository.upsert_user(discord_user_id="6", status="mapped", role_swapped=None)
    fake_notifier.swapped.clear()
    await legacy_service.backfill_role_swaps()
    assert fake_notifier.swapped == []
    assert (await repository.get_user("6"))["role_swapped"] is None

    no_member_settings = make_settings(onboarding_role_id=333, member_role_id=None)
    hooks4, _ = make_webhooks(repository, fake_notifier, fake_clock)
    no_member_service = make_onboarding(
        no_member_settings, repository, fake_notifier, fake_clock, fakes, hooks4
    )
    await no_member_service.backfill_role_swaps()
    assert fake_notifier.swapped == []
    assert (await repository.get_user("6"))["role_swapped"] is None


async def test_main_branch_upgrade_seed_keeps_existing_roles_untouched(
    base_env, repository, fake_notifier, fake_clock, fakes
) -> None:
    store = ConfigStore(repository, SecretStore(), env=base_env)
    settings = await store.initialize()
    assert settings.legacy_hide_channels == (222222222222222222,)
    assert settings.onboarding_role_id == 333333333333333333
    assert settings.member_role_id is None
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)

    await repository.upsert_user(
        discord_user_id="1", status="mapped", role_swapped=None, channel_hidden=None
    )
    await service.backfill_role_swaps()
    assert fake_notifier.swapped == []
    assert (await repository.get_user("1"))["role_swapped"] is None

    inv = await _seed_pending_invite(
        repository, uid="9", invite_id="99", code="c99", status="used", user_status="used"
    )
    fakes.jellyfin.users = [{"Id": "jf-9", "Name": "newbie"}]
    fakes.seerr.ensure_result = {"id": 99, "username": "newbie"}
    await service.provision(inv, "newbie")
    provisioned = await repository.get_user("9")
    assert provisioned is not None
    assert provisioned["status"] == "mapped"
    assert provisioned["role_swapped"] is None
    assert provisioned["channel_hidden"] == 1
    assert fake_notifier.swapped == []
    assert "9" in fake_notifier.hidden


async def test_poll_skips_kicked_guestpass_expired_and_blocklisted_users(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    await _seed_pending_invite(
        repository,
        uid="1",
        invite_id="11",
        code="c11",
        status="used",
        user_status="kicked",
        used_by="alice",
    )
    await _seed_pending_invite(
        repository,
        uid="2",
        invite_id="22",
        code="c22",
        status="used",
        user_status="guestpass_expired",
        used_by="bob",
    )
    await _seed_pending_invite(
        repository,
        uid="3",
        invite_id="33",
        code="c33",
        status="pending",
        user_status="pending",
    )
    await repository.add_blocklist("3", "carol", "x", "admin", "2026-01-01T00:00:00+00:00")
    fakes.wizarr.invitations = [
        {"id": 11, "code": "c11", "status": "used", "used_by": "alice"},
        {"id": 22, "code": "c22", "status": "used", "used_by": "bob"},
        {"id": 33, "code": "c33", "status": "expired"},
    ]
    await onboarding.poll_invitations()
    assert fakes.seerr.ensure_calls == []
    assert fakes.questorr.mappings == []
    assert (await repository.get_user("1"))["status"] == "kicked"
    assert (await repository.get_user("2"))["status"] == "guestpass_expired"
    assert (await repository.get_user("3"))["status"] == "pending"
    assert await _events(repository) == []


async def test_poll_expired_cancels_pending_redemption_guestpass(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    inv = await _seed_pending_invite(repository)
    gp = await repository.upsert_active_guestpass(
        discord_user_id="123",
        duration_seconds=3600,
        action="disable",
        status="pending_redemption",
        created_by="admin",
    )
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "status": "expired"}]
    await onboarding.poll_invitations()
    row = await repository.get_invitation_by_id(inv["id"])
    assert row is not None and row["status"] == "expired"
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "expired"
    gp_row = await repository.get_latest_guestpass("123")
    assert gp_row is not None
    assert gp_row["id"] == gp["id"]
    assert gp_row["status"] == "cancelled"
    assert gp_row["ended_at"] == fake_clock.iso()
    assert await repository.get_active_guestpass("123") is None


@pytest.mark.parametrize(
    ("status", "blocked"),
    [
        ("kicked", False),
        ("guestpass_expired", False),
        ("expired", False),
        ("pending", True),
    ],
)
async def test_provision_skips_non_provisionable_users(
    repository,
    fake_notifier,
    fake_clock,
    fakes,
    onboarding,
    status: str,
    blocked: bool,
) -> None:
    inv = await _seed_pending_invite(repository, status="used", user_status=status, used_by="alice")
    if blocked:
        await repository.add_blocklist("123", "alice", "x", "admin", "2026-01-01T00:00:00+00:00")
    fakes.jellyfin.users = [{"Id": "jf-1", "Name": "alice"}]
    await onboarding.provision(inv, "alice")
    assert fakes.seerr.ensure_calls == []
    assert fakes.questorr.mappings == []
    assert await _events(repository) == []
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == status
    assert user["error_count"] == 0


async def test_provision_rechecks_before_writing_mapped(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    inv = await _seed_pending_invite(repository, status="used", user_status="used")
    fakes.jellyfin.users = [{"Id": "jf-1", "Name": "alice"}]
    original_find = fakes.jellyfin.find_user

    async def find_and_kick(username: str):
        result = await original_find(username)
        await repository.upsert_user(discord_user_id="123", status="kicked")
        return result

    fakes.jellyfin.find_user = find_and_kick
    await onboarding.provision(inv, "alice")
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "kicked"
    assert user["mapped_at"] is None
    assert await _events(repository) == []
    assert not any("You're all set!" in dm["text"] for dm in fake_notifier.dms)


@pytest.mark.parametrize("status", ["kicked", "guestpass_expired", "expired"])
async def test_handle_invite_reinvites_historical_used_statuses_admin_mode(
    make_settings,
    repository,
    fake_notifier,
    fake_clock,
    fakes,
    status: str,
) -> None:
    settings = make_settings(
        self_serve=False,
        invites_channel_id=555,
        allowed_role_ids=frozenset({9}),
    )
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    old_inv = await _seed_pending_invite(
        repository, status="used", user_status=status, used_by="alice"
    )
    fakes.wizarr.create_result = {"id": 66, "code": "c66", "url": "/j/c66"}
    result = await service.handle_invite(
        make_target(), admin_mode=True, is_admin=True, channel_id=None
    )
    assert result.ok is True
    assert result.user_facing == "Invite sent to alice via DM."
    assert len(fakes.wizarr.create_calls) == 1
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "pending"
    assert user["source"] == "admin"
    old_row = await repository.get_invitation_by_id(old_inv["id"])
    assert old_row is not None and old_row["status"] == "deleted"
    new_inv = await repository.get_invitation("123")
    assert new_inv is not None
    assert new_inv["id"] != old_inv["id"]
    assert new_inv["status"] == "pending"
    assert new_inv["wizarr_invite_id"] == "66"


async def test_handle_invite_self_serve_reinvite_obeys_gates(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(
        self_serve=True,
        invites_channel_id=555,
        allowed_role_ids=frozenset({9}),
    )
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await _seed_pending_invite(
        repository, status="used", user_status="guestpass_expired", used_by="alice"
    )
    wrong_channel = await service.handle_invite(
        make_target(roles=(9,)), admin_mode=False, is_admin=False, channel_id=1
    )
    assert wrong_channel.ok is False
    assert wrong_channel.user_facing == "Please use `/invite` in <#555>."
    missing_role = await service.handle_invite(
        make_target(roles=()), admin_mode=False, is_admin=False, channel_id=555
    )
    assert missing_role.ok is False
    assert "role required" in missing_role.summary
    assert fakes.wizarr.create_calls == []
    fresh = await service.handle_invite(
        make_target(roles=(9,)), admin_mode=False, is_admin=False, channel_id=555
    )
    assert fresh.ok is True
    assert len(fakes.wizarr.create_calls) == 1
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "pending"
    assert user["source"] == "command"


async def test_handle_invite_used_user_still_short_circuits(
    repository, fake_notifier, fake_clock, fakes, onboarding
) -> None:
    await _seed_pending_invite(repository, status="used", user_status="used", used_by="alice")
    result = await onboarding.handle_invite(make_target(), admin_mode=False, is_admin=False)
    assert result.ok is True
    assert "Your invite was already used" in result.user_facing
    assert fakes.wizarr.create_calls == []


@pytest.mark.parametrize(
    ("stored_locale", "discord_locale", "default_locale", "expected_dm", "expected_admin"),
    [
        (
            SYNTH_A,
            SYNTH_B,
            SYNTH_A,
            f"[{PREFIX_A}] mapped dm",
            f"[{PREFIX_B}] admin mapped <@123>",
        ),
        (
            None,
            SYNTH_B,
            SYNTH_A,
            f"[{PREFIX_B}] mapped dm",
            f"[{PREFIX_B}] admin mapped <@123>",
        ),
        (
            None,
            "fr-FR",
            SYNTH_A,
            "You're all set!",
            "Mapped <@123>",
        ),
    ],
)
async def test_provision_mapped_notice_locale_chain(
    make_settings,
    repository,
    fake_notifier,
    fake_clock,
    fakes,
    monkeypatch,
    stored_locale: str | None,
    discord_locale: str,
    default_locale: str,
    expected_dm: str,
    expected_admin: str,
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale=discord_locale, default_locale=default_locale)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    inv = await _seed_pending_invite(repository, status="used", used_by="alice")
    if stored_locale is not None:
        await repository.set_user_locale("123", stored_locale)
    fakes.jellyfin.users = [{"Id": "jf-1", "Name": "alice"}]
    await service.provision(inv, "alice")

    dms = [dm["text"] for dm in fake_notifier.dms if dm["discord_id"] == "123"]
    assert dms, "mapped DM was not sent"
    assert any(expected_dm in text for text in dms)
    assert not any("{{" in text or "bot." in text for text in dms)
    assert any(expected_admin in msg for msg in fake_notifier.admin_messages)
    if stored_locale == SYNTH_A:
        assert not any(f"[{PREFIX_B}] mapped" in text for text in dms)
    if discord_locale == SYNTH_B:
        assert not any(f"[{PREFIX_A}] admin" in msg for msg in fake_notifier.admin_messages)


async def test_gate_failure_admin_notice_uses_discord_locale(
    make_settings, repository, fake_notifier, fake_clock, fakes, monkeypatch
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale=SYNTH_B, default_locale=SYNTH_A)
    hooks, _client = make_webhooks(
        repository,
        fake_notifier,
        fake_clock,
        hooks=[_gate_hook()],
        responses=[DeliveryResponse(ok=False, status=500, text="", error="boom")],
    )
    fake_notifier.settings = settings  # type: ignore[attr-defined]
    service = make_onboarding(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result, _relay = await service.issue_invite(make_target(), source="command")
    assert result.ok is False
    assert any(
        f"[{PREFIX_B}] admin gate failed vpn-onboard boom" in msg
        for msg in fake_notifier.admin_messages
    )
    assert not any(f"[{PREFIX_A}] admin" in msg for msg in fake_notifier.admin_messages)
