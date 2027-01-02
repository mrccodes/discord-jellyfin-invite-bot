from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from tests.unit.test_onboarding import (
    PREFIX_A,
    PREFIX_B,
    SYNTH_A,
    SYNTH_B,
    FakeJellyfin,
    FakeQuestorr,
    FakeSeerr,
    FakeWizarr,
    _events,
    _gate_hook,
    _seed_pending_invite,
    install_synthetic_locale,
    make_onboarding,
    make_target,
    make_webhooks,
    synthetic_bot,
)
from usherr.clients.http import ApiError
from usherr.clients.webhooks import DeliveryResponse
from usherr.services.membership import MembershipService


def _fakes() -> SimpleNamespace:
    return SimpleNamespace(
        wizarr=FakeWizarr(),
        jellyfin=FakeJellyfin(),
        seerr=FakeSeerr(),
        questorr=FakeQuestorr(),
    )


def _services(settings, repo, notifier, clock, fakes, hooks):
    onboarding = make_onboarding(settings, repo, notifier, clock, fakes, hooks)
    membership = MembershipService(settings, repo, notifier, clock, hooks, onboarding)
    return membership, onboarding


async def test_on_member_join_ignores_bots_and_outside_guild(
    settings, repository, fake_notifier, fake_clock
) -> None:
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, _fakes(), hooks)
    bot_result = await membership.on_member_join(make_target(is_bot=True))
    assert bot_result.ok is True
    outside = await membership.on_member_join(make_target(in_guild=False))
    assert outside.ok is True
    assert await _events(repository) == []
    assert fake_notifier.dms == []


async def test_on_member_join_default_role_and_auto_invite(
    make_settings, repository, fake_notifier, fake_clock
) -> None:
    settings = make_settings(user_default_discord_role_id=333)
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result = await membership.on_member_join(make_target())
    assert result.ok is True
    assert fake_notifier.roles_granted == ["123"]
    assert len(fakes.wizarr.create_calls) == 1
    assert fakes.wizarr.create_calls[0]["target"].discord_id == "123"
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "pending"
    assert user["source"] == "auto"
    assert fake_notifier.dms and "https://join.test/j/c55" in fake_notifier.dms[0]["text"]
    events = await _events(repository)
    assert [e["type"] for e in events] == ["member.joined", "invite.created"]
    assert events[0]["data"]["discord"]["id"] == "123"
    assert events[0]["data"]["guild_id"] == str(settings.guild_id)


async def test_on_member_join_default_role_exception_is_non_fatal(
    make_settings, repository, fake_notifier, fake_clock, caplog
) -> None:
    settings = make_settings(user_default_discord_role_id=333)
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)

    async def broken_role(discord_id: str) -> bool:
        raise RuntimeError("role failure")

    fake_notifier.grant_default_role = broken_role  # type: ignore[method-assign]
    with caplog.at_level(logging.ERROR, logger="usherr.services.membership"):
        result = await membership.on_member_join(make_target())
    assert result.ok is True
    assert len(fakes.wizarr.create_calls) == 1
    assert "default role assignment failed" in caplog.text


async def test_on_member_join_blocklisted_notifies_admin_no_invite(
    make_settings, repository, fake_notifier, fake_clock
) -> None:
    settings = make_settings(user_default_discord_role_id=333)
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await repository.add_blocklist("123", "alice", "abuse", "admin", "2026-01-01T00:00:00+00:00")
    result = await membership.on_member_join(make_target())
    assert result.ok is True
    assert fake_notifier.roles_granted == ["123"]
    assert fakes.wizarr.create_calls == []
    assert any(
        "Blocklisted user <@123>" in msg and "no invite sent" in msg
        for msg in fake_notifier.admin_messages
    )
    assert [e["type"] for e in await _events(repository)] == ["member.joined"]


async def test_on_member_join_auto_invite_disabled(
    make_settings, repository, fake_notifier, fake_clock
) -> None:
    settings = make_settings(auto_invite=False)
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result = await membership.on_member_join(make_target())
    assert result.ok is True
    assert result.summary == "Auto-invite disabled"
    assert fakes.wizarr.create_calls == []
    assert [e["type"] for e in await _events(repository)] == ["member.joined"]


async def test_on_member_join_existing_mapped_and_used_skip(
    repository, fake_notifier, fake_clock, settings
) -> None:
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await repository.upsert_user(discord_user_id="123", status="mapped")
    mapped = await membership.on_member_join(make_target())
    assert mapped.ok is True
    assert mapped.summary == "Already mapped"
    assert fakes.wizarr.create_calls == []

    await repository.upsert_user(discord_user_id="123", status="used")
    used = await membership.on_member_join(make_target())
    assert used.ok is True
    assert "already used" in used.summary
    assert fakes.wizarr.create_calls == []


async def test_on_member_join_pending_resend_and_used(
    repository, fake_notifier, fake_clock, settings
) -> None:
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    inv = await _seed_pending_invite(repository)
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "url": "/j/c55", "status": "pending"}]
    resent = await membership.on_member_join(make_target())
    assert resent.ok is True
    assert resent.summary == "Pending invite re-sent"
    assert "https://join.test/j/c55" in fake_notifier.dms[-1]["text"]
    assert fakes.wizarr.create_calls == []

    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "status": "used", "used_by": "alice"}]
    fake_notifier.dms.clear()
    used = await membership.on_member_join(make_target())
    assert used.ok is True
    assert "already used" in used.summary
    row = await repository.get_invitation_by_id(inv["id"])
    assert row is not None
    assert row["status"] == "used"
    assert row["used_by"] == "alice"
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "used"
    events = await _events(repository)
    assert "invite.redeemed" in [e["type"] for e in events]


async def test_on_member_join_pending_expired_issues_fresh_invite(
    repository, fake_notifier, fake_clock, settings
) -> None:
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await _seed_pending_invite(repository)
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "status": "expired"}]
    result = await membership.on_member_join(make_target())
    assert result.ok is True
    assert len(fakes.wizarr.create_calls) == 1
    assert fakes.wizarr.create_calls[0]["target"].discord_id == "123"
    assert [e["type"] for e in await _events(repository)] == [
        "member.joined",
        "invite.created",
    ]


async def test_on_member_join_auto_invite_dm_closed(
    repository, fake_notifier, fake_clock, settings
) -> None:
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    fake_notifier.dm_result = False
    result = await membership.on_member_join(make_target())
    assert result.ok is False
    assert result.summary == "Auto-invite failed (DMs closed)"
    assert fakes.wizarr.deleted_invitations == [55]
    assert any(
        "couldn't DM their invite" in msg and "DMs closed" in msg
        for msg in fake_notifier.admin_messages
    )
    assert await repository.get_user("123") is None


async def test_on_member_join_auto_invite_errors_notify_admin(
    repository, fake_notifier, fake_clock, settings
) -> None:
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    fakes.wizarr.create_error = ApiError("wizarr down", status=500)
    result = await membership.on_member_join(make_target())
    assert result.ok is False
    assert result.summary == "Auto-invite failed"
    assert any(
        "Auto-invite for new member <@123>" in msg and "wizarr down" in msg
        for msg in fake_notifier.admin_messages
    )

    fake_notifier.admin_messages.clear()
    fakes.wizarr.create_error = RuntimeError("unexpected")
    result2 = await membership.on_member_join(make_target())
    assert result2.ok is False
    assert any(
        "Auto-invite for new member <@123>" in msg and "unexpected" in msg
        for msg in fake_notifier.admin_messages
    )


async def test_on_member_join_gate_blocked_returns_failure(
    repository, fake_notifier, fake_clock, settings, caplog
) -> None:
    fakes = _fakes()
    hooks, _client = make_webhooks(
        repository,
        fake_notifier,
        fake_clock,
        hooks=[_gate_hook(gate_failure="block")],
        responses=[DeliveryResponse(ok=False, status=500, text="", error="HTTP 500: down")],
    )
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    with caplog.at_level(logging.INFO, logger="usherr.services.membership"):
        result = await membership.on_member_join(make_target())
    assert "auto-invite: sent invite" not in caplog.text
    assert result.ok is False
    assert result.summary == "onboarding gate blocked"
    assert fakes.wizarr.create_calls == []
    assert [e["type"] for e in await _events(repository)] == [
        "member.joined",
        "onboarding.requested",
    ]


async def test_on_member_leave_and_role_lost_events(
    make_settings, repository, fake_notifier, fake_clock
) -> None:
    settings = make_settings(watch_role_ids=frozenset({5, 6}))
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, _fakes(), hooks)
    target = make_target(roles=(5, 7))
    await membership.on_member_leave(target)
    await membership.on_member_role_lost(target, [5, 9], [1, 2])
    events = await _events(repository)
    assert [e["type"] for e in events] == ["member.left", "member.role_lost"]
    assert events[0]["data"] == {
        "discord": {
            "id": "123",
            "username": "alice",
            "display_name": "Alice",
            "roles": ["5", "7"],
        },
        "guild_id": str(settings.guild_id),
    }
    assert events[1]["data"]["removed_roles"] == ["5", "9"]
    assert events[1]["data"]["remaining_roles"] == ["1", "2"]

    # Unwatched role removals and unconfigured watch lists emit nothing.
    await membership.on_member_role_lost(target, [7], [5])
    settings2 = make_settings(watch_role_ids=frozenset())
    hooks2, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership2, _ = _services(settings2, repository, fake_notifier, fake_clock, _fakes(), hooks2)
    await membership2.on_member_role_lost(target, [5], [])
    assert len(await _events(repository)) == 2


@pytest.mark.parametrize(
    ("removed", "remaining"),
    [([7], [5]), ([], [5])],
)
async def test_on_member_role_lost_non_watched_roles_ignored(
    make_settings, repository, fake_notifier, fake_clock, removed, remaining
) -> None:
    settings = make_settings(watch_role_ids=frozenset({5, 6}))
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, _fakes(), hooks)
    await membership.on_member_role_lost(make_target(), removed, remaining)
    assert await _events(repository) == []


@pytest.mark.parametrize("status", ["kicked", "guestpass_expired", "expired"])
async def test_on_member_join_reinvites_historical_used_statuses(
    repository, fake_notifier, fake_clock, settings, status: str
) -> None:
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    old_inv = await _seed_pending_invite(
        repository, status="used", user_status=status, used_by="alice"
    )
    fakes.wizarr.create_result = {"id": 66, "code": "c66", "url": "/j/c66"}
    result = await membership.on_member_join(make_target())
    assert result.ok is True
    assert len(fakes.wizarr.create_calls) == 1
    assert fakes.wizarr.create_calls[0]["target"].discord_id == "123"
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "pending"
    assert user["source"] == "auto"
    old_row = await repository.get_invitation_by_id(old_inv["id"])
    assert old_row is not None and old_row["status"] == "deleted"
    new_inv = await repository.get_invitation("123")
    assert new_inv is not None
    assert new_inv["status"] == "pending"
    assert new_inv["wizarr_invite_id"] == "66"
    assert any("https://join.test/j/c66" in dm["text"] for dm in fake_notifier.dms)


async def test_on_member_join_auto_invite_dm_uses_stored_user_locale(
    make_settings, repository, fake_notifier, fake_clock, monkeypatch
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale=SYNTH_B, default_locale=SYNTH_B)
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await repository.upsert_user(discord_user_id="123", status="pending", locale=SYNTH_A)

    result = await membership.on_member_join(make_target())
    assert result.ok is True
    dms = [dm["text"] for dm in fake_notifier.dms if dm["discord_id"] == "123"]
    assert dms, "auto-invite DM was not sent"
    assert any(text.startswith(f"[{PREFIX_A}] hi Alice") for text in dms)
    assert any(f"[{PREFIX_A}] single use 1" in text for text in dms)
    assert not any(f"[{PREFIX_B}] hi" in text for text in dms)


@pytest.mark.parametrize("seed_row", [True, False])
async def test_on_member_join_auto_invite_dm_null_or_missing_locale_uses_discord_locale(
    make_settings,
    repository,
    fake_notifier,
    fake_clock,
    monkeypatch,
    seed_row: bool,
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale=SYNTH_B, default_locale=SYNTH_A)
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    if seed_row:
        # Stored locale column left NULL.
        await repository.upsert_user(discord_user_id="123", status="pending")

    result = await membership.on_member_join(make_target())
    assert result.ok is True
    dms = [dm["text"] for dm in fake_notifier.dms if dm["discord_id"] == "123"]
    assert dms, "auto-invite DM was not sent"
    assert any(text.startswith(f"[{PREFIX_B}] hi Alice") for text in dms)
    assert not any(f"[{PREFIX_A}] hi" in text for text in dms)
    assert not any("{{" in text or "bot." in text for text in dms)


async def test_on_member_join_auto_invite_dm_falls_back_to_english_not_webui_default(
    make_settings, repository, fake_notifier, fake_clock, monkeypatch
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale="fr-FR", default_locale=SYNTH_A)
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)

    result = await membership.on_member_join(make_target())
    assert result.ok is True
    dms = [dm["text"] for dm in fake_notifier.dms if dm["discord_id"] == "123"]
    assert dms, "auto-invite DM was not sent"
    assert any(text.startswith("Hi Alice! Here is your personal invite link:") for text in dms)
    assert any("This link is single-use and expires in 1 day(s)." in text for text in dms)
    assert not any(f"[{PREFIX_A}]" in text for text in dms)


async def test_on_member_join_pending_resend_dm_locale_selection(
    make_settings, repository, fake_notifier, fake_clock, monkeypatch
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale=SYNTH_B, default_locale=SYNTH_A)
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await _seed_pending_invite(repository)
    await repository.upsert_user(discord_user_id="123", locale=SYNTH_A)
    fakes.wizarr.invitations = [{"id": 55, "code": "c55", "url": "/j/c55", "status": "pending"}]

    result = await membership.on_member_join(make_target())
    assert result.ok is True
    dms = [dm["text"] for dm in fake_notifier.dms if dm["discord_id"] == "123"]
    assert dms, "pending invite DM was not sent"
    assert any(text.startswith(f"[{PREFIX_A}] hi Alice") for text in dms)


async def test_on_member_join_admin_notice_uses_discord_locale(
    make_settings, repository, fake_notifier, fake_clock, monkeypatch
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale=SYNTH_B, default_locale=SYNTH_A)
    fakes = _fakes()
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    membership, _ = _services(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await repository.upsert_user(discord_user_id="123", status="pending", locale=SYNTH_A)
    fakes.wizarr.create_error = RuntimeError("boom")

    result = await membership.on_member_join(make_target())
    assert result.ok is False
    assert any(
        f"[{PREFIX_B}] admin auto invite failed <@123> alice boom" in msg
        for msg in fake_notifier.admin_messages
    )
    assert not any(f"[{PREFIX_A}] admin" in msg for msg in fake_notifier.admin_messages)
