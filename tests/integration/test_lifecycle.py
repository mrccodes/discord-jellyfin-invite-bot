from __future__ import annotations

import base64
import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

from aioresponses import aioresponses

from tests.unit.test_onboarding import make_target
from usherr.clients.jellyfin import JellyfinClient
from usherr.clients.questorr import QuestorrClient
from usherr.clients.seerr import SeerrClient
from usherr.clients.webhooks import HookSpec, WebhookDeliveryClient
from usherr.clients.wizarr import WizarrClient
from usherr.models import RelayFile
from usherr.services.access import AccessService
from usherr.services.membership import MembershipService
from usherr.services.onboarding import OnboardingService
from usherr.services.webhooks import WebhookService
from usherr.state import Repository

WIZARR = "http://wizarr.test"
JELLYFIN = "http://jellyfin.test"
SEERR = "http://seerr.test/api/v1"
QUESTORR = "http://questorr.test"


def _stack(
    settings,
    repo: Repository,
    notifier,
    clock,
    session,
    hooks: list[HookSpec] | None = None,
) -> SimpleNamespace:
    wizarr = WizarrClient(session, settings)
    jellyfin = JellyfinClient(session, settings)
    seerr = SeerrClient(session, settings)
    questorr = QuestorrClient(session, settings)
    delivery = WebhookDeliveryClient(session)
    webhooks = WebhookService(repo, hooks or [], delivery, notifier, clock)
    onboarding = OnboardingService(
        settings,
        repo,
        wizarr,
        jellyfin,
        seerr,
        questorr,
        notifier,
        clock,
        webhooks,
    )
    membership = MembershipService(settings, repo, notifier, clock, webhooks, onboarding)
    access = AccessService(
        settings,
        repo,
        wizarr,
        jellyfin,
        seerr,
        questorr,
        notifier,
        clock,
        webhooks,
        onboarding,
    )
    return SimpleNamespace(
        wizarr=wizarr,
        jellyfin=jellyfin,
        seerr=seerr,
        questorr=questorr,
        webhooks=webhooks,
        onboarding=onboarding,
        membership=membership,
        access=access,
    )


def _gate_hook() -> HookSpec:
    return HookSpec(
        name="vpn-onboard",
        url="https://n8n.test/hook",
        events=frozenset({"onboarding.requested"}),
        gate=True,
        gate_failure="block",
        retries=0,
        payload={
            "event": "${event.type}",
            "discord_id": "${data.discord.id}",
            "source": "${data.source}",
            "guestpass": "${data.guestpass}",
        },
    )


def _mock_questorr_login(mocked: aioresponses, token: str = "auth-token") -> None:
    mocked.post(
        f"{QUESTORR}/api/auth/login",
        payload={"success": True},
        status=200,
        headers={"Set-Cookie": f"auth_token={token}; Path=/"},
    )


def _requests_for(mocked: aioresponses, method: str, url: str) -> list[Any]:
    out: list[Any] = []
    for (req_method, req_url), calls in mocked.requests.items():
        if req_method == method and str(req_url) == url:
            out.extend(calls)
    return out


async def test_join_gate_invite_redeem_mapping_flow(
    settings,
    repository,
    fake_notifier,
    fake_clock,
    aiohttp_session,
) -> None:
    stack = _stack(
        settings,
        repository,
        fake_notifier,
        fake_clock,
        aiohttp_session,
        hooks=[_gate_hook()],
    )
    target = make_target()
    conf_bytes = b"[Interface]\nPrivateKey = test\n"
    relay_response = {
        "dm_message": "Open WireGuard and import the attached profile.",
        "dm_files": [
            {
                "filename": "usherr.conf",
                "content_base64": base64.b64encode(conf_bytes).decode("ascii"),
            }
        ],
    }

    with aioresponses() as mocked:
        mocked.post("https://n8n.test/hook", payload=relay_response, status=200)
        mocked.post(
            f"{WIZARR}/api/invitations",
            payload={"invitation": {"id": 55, "code": "c55", "url": "/j/c55"}},
            status=200,
        )
        result = await stack.membership.on_member_join(target)

    assert result.ok is True
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "pending"
    assert user["source"] == "auto"
    invitation = await repository.get_invitation("123")
    assert invitation is not None
    assert invitation["wizarr_invite_id"] == "55"
    assert invitation["status"] == "pending"
    assert len(fake_notifier.dms) == 1
    dm = fake_notifier.dms[0]
    assert dm["text"].startswith("Open WireGuard and import the attached profile.")
    assert "https://join.test/j/c55" in dm["text"]
    assert dm["files"] == [RelayFile(filename="usherr.conf", content=conf_bytes)]
    gate_requests = _requests_for(mocked, "POST", "https://n8n.test/hook")
    assert len(gate_requests) == 1
    assert json.loads(gate_requests[0].kwargs["data"]) == {
        "event": "onboarding.requested",
        "discord_id": "123",
        "source": "auto",
        "guestpass": False,
    }

    with aioresponses() as mocked:
        mocked.get(
            f"{WIZARR}/api/invitations",
            payload={
                "invitations": [{"id": 55, "code": "c55", "status": "used", "used_by": "<User 6>"}]
            },
            status=200,
        )
        mocked.get(
            f"{WIZARR}/api/users",
            payload={"users": [{"id": 6, "username": "alice"}]},
            status=200,
        )
        mocked.get(
            f"{JELLYFIN}/Users",
            payload=[{"Id": "jf-1", "Name": "alice"}],
            status=200,
        )
        mocked.post(
            f"{SEERR}/user/import-from-jellyfin",
            payload={"createdUsers": [{"id": 77, "username": "alice", "displayName": "Alice"}]},
            status=200,
        )
        _mock_questorr_login(mocked)
        mocked.post(
            f"{QUESTORR}/api/user-mappings",
            payload={"success": True},
            status=200,
        )
        await stack.onboarding.poll_invitations()

    mapped = await repository.get_user("123")
    assert mapped is not None
    assert mapped["status"] == "mapped"
    assert mapped["jellyfin_user_id"] == "jf-1"
    assert mapped["jellyfin_username"] == "alice"
    assert mapped["seerr_user_id"] == "77"
    assert mapped["mapped_at"] == fake_clock.iso()
    assert mapped["channel_hidden"] is None
    assert mapped["role_swapped"] is None
    used_invite = await repository.get_invitation("123")
    assert used_invite is not None
    assert used_invite["status"] == "used"
    assert used_invite["used_by"] == "alice"
    mapping_requests = _requests_for(mocked, "POST", f"{QUESTORR}/api/user-mappings")
    assert len(mapping_requests) == 1
    assert mapping_requests[0].kwargs["json"] == {
        "discordUserId": "123",
        "seerrUserId": "77",
        "discordUsername": "alice",
        "discordDisplayName": "Alice",
        "seerrUsername": "alice",
        "seerrDisplayName": "Alice",
    }
    assert fake_notifier.hidden == []
    assert fake_notifier.swapped == []
    assert any("You're all set!" in dm["text"] for dm in fake_notifier.dms)
    assert any("Mapped" in msg for msg in fake_notifier.admin_messages)
    event_types = await _event_types(repository)
    assert event_types == [
        "member.joined",
        "onboarding.requested",
        "invite.created",
        "invite.redeemed",
        "user.mapped",
    ]


async def _event_types(repo: Repository) -> list[str]:
    async with repo.read() as conn:
        cursor = await conn.execute("SELECT type FROM events ORDER BY rowid")
        rows = await cursor.fetchall()
    return [str(row[0]) for row in rows]


async def test_kick_full_cleanup_flow(
    settings,
    repository,
    fake_notifier,
    fake_clock,
    aiohttp_session,
) -> None:
    stack = _stack(settings, repository, fake_notifier, fake_clock, aiohttp_session)
    await repository.upsert_user(
        discord_user_id="123",
        discord_username="alice",
        discord_display_name="Alice",
        status="mapped",
        source="command",
        jellyfin_user_id="jf-1",
        jellyfin_username="alice",
        seerr_user_id="77",
    )
    await repository.create_invitation(
        discord_user_id="123",
        wizarr_invite_id="55",
        invite_code="c55",
        status="pending",
        source="command",
        used_by="<User 6>",
    )

    with aioresponses() as mocked:
        mocked.delete(f"{WIZARR}/api/invitations/55", status=204)
        mocked.delete(f"{JELLYFIN}/Users/jf-1", status=204)
        mocked.delete(f"{SEERR}/user/77", status=204)
        _mock_questorr_login(mocked)
        mocked.delete(
            f"{QUESTORR}/api/user-mappings/123",
            payload={"success": True},
            status=200,
        )
        mocked.delete(f"{WIZARR}/api/users/6", status=204)
        result = await stack.access.kick(make_target(), reason="abuse", confirm=True, actor="admin")

    assert result.ok is True
    assert [step.name for step in result.steps] == [
        "blocklist",
        "wizarr_invitation",
        "jellyfin",
        "seerr",
        "questorr",
        "wizarr_user",
        "discord",
        "state",
    ]
    assert await repository.is_blocklisted("123") is True
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "kicked"
    assert user["kick_reason"] == "abuse"
    assert user["kicked_by"] == "admin"
    assert user["jellyfin_user_id"] == "jf-1"
    assert user["seerr_user_id"] == "77"
    invitation = await repository.get_invitation("123")
    assert invitation is not None and invitation["status"] == "deleted"
    assert fake_notifier.kicked == ["123"]
    assert fake_notifier.kick_reasons == ["abuse"]
    assert fake_notifier.dms == []
    assert any("Kick completed for alice" in m for m in fake_notifier.admin_messages)
    assert await _event_types(repository) == ["user.blocklisted", "user.kicked"]


async def test_guestpass_pending_redeem_expire_flow(
    settings,
    repository,
    fake_notifier,
    fake_clock,
    aiohttp_session,
) -> None:
    stack = _stack(settings, repository, fake_notifier, fake_clock, aiohttp_session)
    target = make_target()
    with aioresponses() as mocked:
        mocked.get(f"{JELLYFIN}/Users", payload=[], status=200)
        mocked.post(
            f"{WIZARR}/api/invitations",
            payload={"invitation": {"id": 55, "code": "c55", "url": "/j/c55"}},
            status=200,
        )
        granted = await stack.access.guestpass(
            target, timedelta(hours=2), reason="trial", actor="admin"
        )
    assert granted.ok is True
    pending = await repository.get_active_guestpass("123")
    assert pending is not None
    assert pending["status"] == "pending_redemption"
    assert pending["expires_at"] is None
    assert pending["duration_seconds"] == 7200
    invitation = await repository.get_invitation("123")
    assert invitation is not None and invitation["is_guestpass"] == 1
    assert "guest pass" in fake_notifier.dms[0]["text"].lower()

    with aioresponses() as mocked:
        mocked.get(
            f"{WIZARR}/api/invitations",
            payload={
                "invitations": [{"id": 55, "code": "c55", "status": "used", "used_by": "alice"}]
            },
            status=200,
        )
        mocked.get(
            f"{JELLYFIN}/Users",
            payload=[{"Id": "jf-1", "Name": "alice"}],
            status=200,
        )
        mocked.post(
            f"{SEERR}/user/import-from-jellyfin",
            payload={"createdUsers": [{"id": 77, "username": "alice"}]},
            status=200,
        )
        _mock_questorr_login(mocked)
        mocked.post(f"{QUESTORR}/api/user-mappings", payload={"success": True}, status=200)
        await stack.onboarding.poll_invitations()

    active = await repository.get_active_guestpass("123")
    assert active is not None
    assert active["status"] == "active"
    assert active["jellyfin_user_id"] == "jf-1"
    expires_at = (fake_clock.now() + timedelta(hours=2)).isoformat(timespec="seconds")
    assert active["expires_at"] == expires_at
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "mapped"
    assert "user.guestpass.granted" in await _event_types(repository)

    fake_clock.advance(hours=2)
    with aioresponses() as mocked:
        mocked.get(
            f"{JELLYFIN}/Users/jf-1",
            payload={
                "Id": "jf-1",
                "Name": "alice",
                "Policy": {"IsDisabled": False, "Keep": "x"},
            },
            status=200,
        )
        mocked.post(f"{JELLYFIN}/Users/jf-1/Policy", status=204)
        await stack.access.run_maintenance()

    expired = await repository.get_latest_guestpass("123")
    assert expired is not None
    assert expired["status"] == "expired"
    assert expired["ended_at"] == fake_clock.iso()
    user_after = await repository.get_user("123")
    assert user_after is not None and user_after["status"] == "mapped"
    policy_requests = _requests_for(mocked, "POST", f"{JELLYFIN}/Users/jf-1/Policy")
    assert len(policy_requests) == 1
    assert policy_requests[0].kwargs["json"] == {"IsDisabled": True, "Keep": "x"}
    assert any("guest pass has expired" in dm["text"].lower() for dm in fake_notifier.dms)
    assert any("Guest pass expired" in m for m in fake_notifier.admin_messages)
    assert "user.guestpass.expired" in await _event_types(repository)


async def test_suspension_and_restore_flow(
    settings,
    repository,
    fake_notifier,
    fake_clock,
    aiohttp_session,
) -> None:
    stack = _stack(settings, repository, fake_notifier, fake_clock, aiohttp_session)
    await repository.upsert_user(
        discord_user_id="123",
        discord_username="alice",
        discord_display_name="Alice",
        status="mapped",
        source="command",
        jellyfin_user_id="jf-1",
        jellyfin_username="alice",
        seerr_user_id="77",
    )
    target = make_target()

    with aioresponses() as mocked:
        mocked.get(
            f"{JELLYFIN}/Users/jf-1",
            payload={
                "Id": "jf-1",
                "Name": "alice",
                "Policy": {"IsDisabled": False, "Keep": "original"},
            },
            status=200,
        )
        mocked.post(f"{JELLYFIN}/Users/jf-1/Policy", status=204)
        suspended = await stack.access.suspend(
            target, timedelta(hours=2), reason="rule break", actor="admin"
        )
    assert suspended.ok is True
    policy_requests = _requests_for(mocked, "POST", f"{JELLYFIN}/Users/jf-1/Policy")
    assert policy_requests[0].kwargs["json"] == {
        "IsDisabled": True,
        "Keep": "original",
    }
    susp = await repository.get_active_suspension("123")
    assert susp is not None
    assert susp["ends_at"] == (fake_clock.now() + timedelta(hours=2)).isoformat(timespec="seconds")
    assert fake_notifier.dms
    assert "user.suspended" in await _event_types(repository)

    fake_clock.advance(hours=2)
    with aioresponses() as mocked:
        mocked.get(
            f"{JELLYFIN}/Users/jf-1",
            payload={
                "Id": "jf-1",
                "Name": "alice",
                "Policy": {"IsDisabled": True, "Keep": "changed-concurrently"},
            },
            status=200,
        )
        mocked.post(f"{JELLYFIN}/Users/jf-1/Policy", status=204)
        # reconcile_access re-reads the policy after the suspension is ended.
        mocked.get(
            f"{JELLYFIN}/Users/jf-1",
            payload={
                "Id": "jf-1",
                "Name": "alice",
                "Policy": {"IsDisabled": False, "Keep": "changed-concurrently"},
            },
            status=200,
        )
        await stack.access.run_maintenance()
    assert await repository.get_active_suspension("123") is None
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "mapped"
    restore_requests = _requests_for(mocked, "POST", f"{JELLYFIN}/Users/jf-1/Policy")
    assert len(restore_requests) == 1
    assert restore_requests[0].kwargs["json"] == {
        "IsDisabled": False,
        "Keep": "changed-concurrently",
    }
    assert any("restored" in dm["text"] for dm in fake_notifier.dms)
    assert any("Suspension ended" in m for m in fake_notifier.admin_messages)
    assert "user.unsuspended" in await _event_types(repository)
