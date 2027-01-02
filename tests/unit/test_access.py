from __future__ import annotations

import logging
from datetime import timedelta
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
from usherr.models import DmFailed
from usherr.services.access import AccessService


def _fakes() -> SimpleNamespace:
    return SimpleNamespace(
        wizarr=FakeWizarr(),
        jellyfin=FakeJellyfin(),
        seerr=FakeSeerr(),
        questorr=FakeQuestorr(),
    )


def _make_access(settings, repo, notifier, clock, fakes, hooks):
    onboarding = make_onboarding(settings, repo, notifier, clock, fakes, hooks)
    access = AccessService(
        settings,
        repo,
        fakes.wizarr,
        fakes.jellyfin,
        fakes.seerr,
        fakes.questorr,
        notifier,
        clock,
        hooks,
        onboarding,
    )
    return access, onboarding


@pytest.fixture
def fakes() -> SimpleNamespace:
    return _fakes()


@pytest.fixture
def webhooks(repository, fake_notifier, fake_clock):
    service, _ = make_webhooks(repository, fake_notifier, fake_clock)
    return service


@pytest.fixture
def access(settings, repository, fake_notifier, fake_clock, fakes, webhooks):
    service, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, webhooks)
    return service


async def _seed_mapped_user(
    repository,
    *,
    uid: str = "123",
    username: str = "alice",
    display: str = "Alice",
    jf_id: str | None = "jf-1",
    jf_username: str | None = "alice",
    seerr_id: str | None = "7",
    status: str = "mapped",
) -> dict:
    return await repository.upsert_user(
        discord_user_id=uid,
        discord_username=username,
        discord_display_name=display,
        status=status,
        source="command",
        jellyfin_user_id=jf_id,
        jellyfin_username=jf_username,
        seerr_user_id=seerr_id,
    )


# ---- /kick ----


async def test_kick_preview_does_not_execute(repository, fake_notifier, fakes, access) -> None:
    result = await access.kick(make_target(), reason="abuse", actor="admin")
    assert result.ok is True
    assert result.summary == "Kick preview (not executed)"
    assert "Preview: would blocklist" in result.user_facing
    assert await repository.get_blocklist("123") is None
    assert fake_notifier.kicked == []
    assert fakes.jellyfin.deleted == []
    assert await _events(repository) == []


async def test_kick_happy_path_ordering_and_cleanup(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    inv = await repository.create_invitation(
        discord_user_id="123",
        wizarr_invite_id="55",
        invite_code="c55",
        status="pending",
        source="command",
        used_by="<User 6>",
    )
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        ends_at="2026-02-01T00:00:00+00:00",
    )
    await repository.upsert_active_guestpass(
        discord_user_id="123",
        duration_seconds=3600,
        expires_at="2026-02-01T00:00:00+00:00",
        status="active",
    )
    blocklist_at_kick: list[bool] = []
    original_kick = fake_notifier.kick_member

    async def recording_kick(discord_id: str, reason: str = "") -> bool:
        blocklist_at_kick.append(await repository.is_blocklisted(discord_id))
        return await original_kick(discord_id, reason=reason)

    fake_notifier.kick_member = recording_kick  # type: ignore[method-assign]

    result = await access.kick(make_target(), reason="abuse", confirm=True, actor="admin1")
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
    assert all(step.ok for step in result.steps)
    assert blocklist_at_kick == [True]
    block = await repository.get_blocklist("123")
    assert block is not None
    assert block["reason"] == "abuse"
    assert block["added_by"] == "admin1"
    assert block["added_at"] == fake_clock.iso()
    assert fakes.wizarr.deleted_invitations == ["55"]
    deleted_inv = await repository.get_invitation_by_id(inv["id"])
    assert deleted_inv is not None and deleted_inv["status"] == "deleted"
    assert fakes.jellyfin.deleted == ["jf-1"]
    assert fakes.seerr.deleted == ["7"]
    assert fakes.questorr.deleted == ["123"]
    assert fakes.wizarr.deleted_users == [6]
    assert fake_notifier.kicked == ["123"]
    assert fake_notifier.kick_reasons == ["abuse"]
    assert fake_notifier.dms == []
    assert await repository.get_active_suspension("123") is None
    assert await repository.get_active_guestpass("123") is None
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "kicked"
    assert user["kicked_at"] == fake_clock.iso()
    assert user["kicked_by"] == "admin1"
    assert user["kick_reason"] == "abuse"
    assert user["jellyfin_user_id"] == "jf-1"
    assert user["seerr_user_id"] == "7"
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.blocklisted", "user.kicked"]
    assert events[0]["data"]["reason"] == "abuse"
    assert events[0]["data"]["by"] == "admin1"
    kicked_data = events[1]["data"]
    assert kicked_data["reason"] == "abuse"
    assert [s["name"] for s in kicked_data["steps"]] == [
        "blocklist",
        "wizarr_invitation",
        "jellyfin",
        "seerr",
        "questorr",
        "wizarr_user",
        "discord",
        "state",
    ]
    assert all(s["ok"] for s in kicked_data["steps"])
    assert any("blocklist: ok" in m for m in fake_notifier.admin_messages)


async def test_kick_without_user_record_skips_missing_services(
    repository, fake_notifier, fakes, access
) -> None:
    result = await access.kick(make_target(username="ghost"), confirm=True, actor="admin")
    assert result.ok is True
    steps = {step.name: step for step in result.steps}
    assert steps["wizarr_invitation"].skipped is True
    assert steps["jellyfin"].skipped is True
    assert steps["seerr"].skipped is True
    assert steps["wizarr_user"].skipped is True
    assert steps["discord"].ok is True
    assert steps["state"].ok is True
    assert fakes.seerr.find_calls == ["ghost"]
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "kicked"
    assert user["discord_username"] == "ghost"


async def test_kick_404s_are_already_gone_success(repository, fake_notifier, fakes, access) -> None:
    await _seed_mapped_user(repository)
    await _seed_pending_invite(repository)
    await repository.create_invitation(
        discord_user_id="123",
        wizarr_invite_id="56",
        status="pending",
        used_by="<User 6>",
    )
    inv = await repository.get_invitation("123")
    assert inv is not None
    fakes.wizarr.delete_invitation_errors["56"] = ApiError("gone", status=404)
    fakes.jellyfin.delete_user_errors["jf-1"] = ApiError("gone", status=404)
    fakes.seerr.delete_user_errors["7"] = ApiError("gone", status=404)
    fakes.questorr.delete_errors["123"] = ApiError("gone", status=404)
    fakes.wizarr.delete_user_errors[6] = ApiError("gone", status=404)

    result = await access.kick(make_target(), confirm=True)
    assert result.ok is True
    steps = {step.name: step for step in result.steps}
    assert steps["jellyfin"].detail == "already gone"
    assert steps["seerr"].detail == "already gone"
    assert steps["questorr"].detail == "already gone"
    assert steps["wizarr_user"].detail == "already gone"
    assert steps["wizarr_invitation"].ok is True


async def test_kick_seerr_delete_disabled(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(kick_delete_seerr=False)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    access, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await _seed_mapped_user(repository)
    result = await access.kick(make_target(), confirm=True)
    assert result.ok is True
    steps = {step.name: step for step in result.steps}
    assert steps["seerr"].skipped is True
    assert steps["seerr"].detail == "KICK_DELETE_SEERR disabled"
    assert fakes.seerr.deleted == []


async def test_kick_seerr_resolves_by_jellyfin_id_when_not_stored(
    repository, fake_notifier, fakes, access
) -> None:
    await _seed_mapped_user(repository, seerr_id=None)
    fakes.seerr.find_map["jf-1"] = {"id": 88, "username": "alice"}
    result = await access.kick(make_target(), confirm=True)
    assert result.ok is True
    assert fakes.seerr.find_calls == ["jf-1"]
    assert fakes.seerr.deleted == ["88"]


async def test_kick_discord_forbidden_is_partial_failure(
    repository, fake_notifier, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    fake_notifier.kick_result = False
    result = await access.kick(make_target(), confirm=True)
    assert result.ok is False
    assert result.summary == "Kick completed with issues for alice"
    steps = {step.name: step for step in result.steps}
    assert steps["discord"].ok is False
    assert "kick failed" in steps["discord"].detail
    assert steps["state"].ok is True
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "kicked"
    assert await repository.is_blocklisted("123") is True
    assert fake_notifier.kicked == []


async def test_kick_service_errors_isolated_and_nonfatal_wizarr_cleanup(
    repository, fake_notifier, fake_clock, fakes, access, caplog
) -> None:
    await _seed_mapped_user(repository)
    inv = await repository.create_invitation(
        discord_user_id="123",
        wizarr_invite_id="55",
        status="pending",
        used_by="<User 6>",
    )
    fakes.wizarr.delete_invitation_error = ApiError("wizarr down", status=500)
    fakes.jellyfin.delete_user_error = ApiError("jellyfin forbidden", status=403)
    fakes.seerr.delete_user_error = ApiError("seerr down", status=500)
    fakes.questorr.delete_error = ApiError("questorr down", status=500)
    fakes.wizarr.delete_user_errors[6] = ApiError("wizarr user error", status=500)

    with caplog.at_level(logging.WARNING, logger="usherr.services.access"):
        result = await access.kick(make_target(), confirm=True)
    assert result.ok is False
    steps = {step.name: step for step in result.steps}
    assert steps["wizarr_invitation"].ok is False
    assert steps["jellyfin"].ok is False
    assert steps["seerr"].ok is False
    assert steps["questorr"].ok is False
    assert steps["wizarr_user"].ok is True
    assert steps["wizarr_user"].skipped is True
    assert steps["discord"].ok is True
    assert steps["state"].ok is True
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "kicked"
    row = await repository.get_invitation_by_id(inv["id"])
    assert row is not None and row["status"] == "pending"
    assert "Wizarr user cleanup failed" in caplog.text


async def test_kick_wizarr_cleanup_unresolvable_skipped(repository, fake_notifier, access) -> None:
    await _seed_mapped_user(repository, jf_username="alice")
    result = await access.kick(make_target(), confirm=True)
    steps = {step.name: step for step in result.steps}
    assert steps["wizarr_user"].skipped is True
    assert steps["wizarr_user"].detail == "not resolvable"
    assert result.ok is True


# ---- /suspend and /unsuspend ----


async def test_suspend_no_jellyfin_account(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    result = await access.suspend(make_target(), timedelta(hours=2), reason="test")
    assert result.ok is False
    assert result.user_facing == "No Jellyfin account found for this user."
    assert fakes.jellyfin.updated_policies == []
    assert await repository.get_active_suspension("123") is None


async def test_suspend_creates_disables_jellyfin_and_notifies(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False, "Other": "keep"}
    result = await access.suspend(
        make_target(), timedelta(hours=2), reason="rule break", actor="admin"
    )
    ends_at = (fake_clock.now() + timedelta(hours=2)).isoformat(timespec="seconds")
    assert result.ok is True
    assert ends_at in result.user_facing
    assert fakes.jellyfin.updated_policies == [("jf-1", {"IsDisabled": True, "Other": "keep"})]
    susp = await repository.get_active_suspension("123")
    assert susp is not None
    assert susp["jellyfin_user_id"] == "jf-1"
    assert susp["starts_at"] == fake_clock.iso()
    assert susp["ends_at"] == ends_at
    assert susp["reason"] == "rule break"
    assert susp["created_by"] == "admin"
    assert susp["original_disabled"] == 0
    assert any(ends_at in dm["text"] for dm in fake_notifier.dms)
    assert any("Suspended" in msg for msg in fake_notifier.admin_messages)
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.suspended"]
    assert events[0]["data"]["jellyfin_user_id"] == "jf-1"
    assert events[0]["data"]["until"] == ends_at
    assert events[0]["data"]["reason"] == "rule break"


async def test_suspend_resolves_jellyfin_by_username(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository, jf_id=None, jf_username="alice-jf")
    fakes.jellyfin.users = [{"Id": "jf-9", "Name": "alice-jf"}]
    fakes.jellyfin.policies["jf-9"] = {"IsDisabled": False}
    result = await access.suspend(make_target(), timedelta(minutes=30))
    assert result.ok is True
    assert fakes.jellyfin.updated_policies[0][0] == "jf-9"
    susp = await repository.get_active_suspension("123")
    assert susp is not None and susp["jellyfin_user_id"] == "jf-9"


async def test_suspend_refuses_already_disabled(repository, fake_notifier, fakes, access) -> None:
    await _seed_mapped_user(repository)
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": True}
    result = await access.suspend(make_target(), timedelta(hours=2))
    assert result.ok is False
    assert result.user_facing == (
        "Jellyfin account is already disabled outside usherr; refusing to claim ownership."
    )
    assert fakes.jellyfin.updated_policies == []
    assert await repository.get_active_suspension("123") is None


async def test_suspend_updates_existing_suspension_without_stacking(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    first = await access.suspend(make_target(), timedelta(hours=2))
    assert first.ok is True
    first_susp = await repository.get_active_suspension("123")
    assert first_susp is not None
    fake_clock.advance(hours=1)
    second = await access.suspend(make_target(), timedelta(minutes=30), reason="shorten")
    assert second.ok is True
    rows = await repository.list_active_suspensions()
    assert len(rows) == 1
    assert rows[0]["id"] == first_susp["id"]
    expected = (fake_clock.now() + timedelta(minutes=30)).isoformat(timespec="seconds")
    assert rows[0]["ends_at"] == expected
    assert rows[0]["reason"] == "shorten"
    assert len(fakes.jellyfin.updated_policies) == 1


async def test_suspend_policy_errors(repository, fake_notifier, fakes, access) -> None:
    await _seed_mapped_user(repository)
    fakes.jellyfin.get_policy_errors["jf-1"] = ApiError("missing", status=404)
    missing = await access.suspend(make_target(), timedelta(hours=1))
    assert missing.ok is False
    assert missing.user_facing == "No Jellyfin account found for this user."

    fakes.jellyfin.get_policy_errors["jf-1"] = ApiError("denied", status=403)
    denied_read = await access.suspend(make_target(), timedelta(hours=1))
    assert denied_read.ok is False
    assert "403" in denied_read.user_facing

    fakes.jellyfin.get_policy_errors.clear()
    fakes.jellyfin.update_policy_errors["jf-1"] = ApiError("forbidden", status=403)
    denied_write = await access.suspend(make_target(), timedelta(hours=1))
    assert denied_write.ok is False
    assert "Jellyfin refused to disable this account (403 Forbidden)" in denied_write.user_facing
    assert await repository.get_active_suspension("123") is None


async def test_suspend_dm_failure_is_non_fatal(repository, fake_notifier, fakes, access) -> None:
    await _seed_mapped_user(repository)
    fake_notifier.dm_result = False
    result = await access.suspend(make_target(), timedelta(hours=1))
    assert result.ok is True
    assert any("Suspended" in msg for msg in fake_notifier.admin_messages)


async def test_unsuspend_no_active_suspension(repository, fake_notifier, fakes, access) -> None:
    result = await access.unsuspend(make_target())
    assert result.ok is False
    assert result.user_facing == "No active suspension."


async def test_unsuspend_restores_preserving_concurrent_policy(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        starts_at="2026-01-01T12:00:00+00:00",
        ends_at="2026-01-01T14:00:00+00:00",
        original_disabled=False,
    )
    fakes.jellyfin.policies["jf-1"] = {
        "IsDisabled": True,
        "Concurrent": "changed",
    }
    result = await access.unsuspend(make_target(), actor="admin")
    assert result.ok is True
    assert fakes.jellyfin.updated_policies[-1] == (
        "jf-1",
        {"IsDisabled": False, "Concurrent": "changed"},
    )
    assert await repository.get_active_suspension("123") is None
    rows = await repository.list_active_suspensions()
    assert rows == []
    assert any("restored" in dm["text"] for dm in fake_notifier.dms)
    assert any("Unsuspended" in msg for msg in fake_notifier.admin_messages)
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.unsuspended"]


async def test_unsuspend_ends_first_then_reconciles_once(
    repository, fake_notifier, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        ends_at="2026-02-01T00:00:00+00:00",
    )
    fakes.jellyfin.get_policy_errors["jf-1"] = ApiError("gone", status=404)
    result = await access.unsuspend(make_target())
    assert result.ok is True
    assert result.summary == "Unsuspended alice"
    assert fakes.jellyfin.updated_policies == []
    assert await repository.get_active_suspension("123") is None

    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        ends_at="2026-02-01T00:00:00+00:00",
    )
    fakes.jellyfin.get_policy_errors["jf-1"] = ApiError("denied", status=403)
    result_403 = await access.unsuspend(make_target())
    assert result_403.ok is True
    assert await repository.get_active_suspension("123") is None
    assert any("Could not check Jellyfin access state" in m for m in fake_notifier.admin_messages)


# ---- /guestpass ----


async def test_guestpass_scenario1_no_account_creates_pending(
    settings, repository, fake_notifier, fake_clock, fakes, access
) -> None:
    result = await access.guestpass(
        make_target(), timedelta(hours=2), reason="trial", actor="admin"
    )
    assert result.ok is True
    assert len(fakes.wizarr.create_calls) == 1
    call = fakes.wizarr.create_calls[0]
    assert call["label"] == "guestpass:123 (alice)"
    assert call["expires_in_days"] == 1
    assert call["duration"] == "1"
    gp = await repository.get_latest_guestpass("123")
    assert gp is not None
    assert gp["status"] == "pending_redemption"
    assert gp["expires_at"] is None
    assert gp["duration_seconds"] == 7200
    assert gp["action"] == "disable"
    assert gp["created_by"] == "admin"
    assert gp["jellyfin_user_id"] is None
    assert any("guest pass" in dm["text"].lower() for dm in fake_notifier.dms)
    events = await _events(repository)
    assert [e["type"] for e in events] == ["invite.created", "user.guestpass.granted"]
    assert events[1]["data"] == {
        "discord": {
            "id": "123",
            "username": "alice",
            "display_name": "Alice",
            "roles": [],
        },
        "jellyfin_user_id": None,
        "expires_at": None,
        "action": "disable",
        "duration_seconds": 7200,
    }


async def test_guestpass_scenario2_replaces_pending_invite(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_pending_invite(repository)
    fakes.wizarr.create_result = {"id": 66, "code": "c66", "url": "/j/c66"}
    result = await access.guestpass(make_target(), timedelta(hours=1), actor="admin")
    assert result.ok is True
    assert fakes.wizarr.deleted_invitations == ["55"]
    old_row = await repository.get_invitation_by_id(1)
    assert old_row is not None and old_row["status"] == "deleted"
    new_row = await repository.get_invitation("123")
    assert new_row is not None
    assert new_row["wizarr_invite_id"] == "66"
    assert new_row["status"] == "pending"
    assert new_row["is_guestpass"] == 1
    gp = await repository.get_latest_guestpass("123")
    assert gp is not None and gp["status"] == "pending_redemption"
    assert "https://join.test/j/c66" in fake_notifier.dms[-1]["text"]


async def test_guestpass_scenario1_pending_delete_404_tolerated(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_pending_invite(repository)
    fakes.wizarr.delete_invitation_errors["55"] = ApiError("gone", status=404)
    result = await access.guestpass(make_target(), timedelta(minutes=30))
    assert result.ok is True
    old_row = await repository.get_invitation_by_id(1)
    assert old_row is not None and old_row["status"] == "deleted"


async def test_guestpass_scenario1_gate_blocked_returns_failure(
    repository, fake_notifier, fake_clock, fakes, settings
) -> None:
    hooks, _ = make_webhooks(
        repository,
        fake_notifier,
        fake_clock,
        hooks=[_gate_hook(gate_failure="block")],
        responses=[DeliveryResponse(ok=False, status=500, text="", error="HTTP 500: down")],
    )
    access, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    result = await access.guestpass(make_target(), timedelta(hours=1))
    assert result.ok is False
    assert result.summary == "onboarding gate blocked"
    assert fakes.wizarr.create_calls == []
    assert await repository.get_latest_guestpass("123") is None


async def test_guestpass_scenario1_dm_failed_propagates(
    repository, fake_notifier, fakes, access
) -> None:
    fake_notifier.dm_result = False
    with pytest.raises(DmFailed):
        await access.guestpass(make_target(), timedelta(hours=1))
    assert await repository.get_latest_guestpass("123") is None


async def test_guestpass_scenario1_api_error_returns_failure(
    repository, fake_notifier, fakes, access
) -> None:
    fakes.wizarr.create_error = ApiError("wizarr down", status=500)
    result = await access.guestpass(make_target(), timedelta(hours=1))
    assert result.ok is False
    assert result.user_facing == (
        "Couldn't create a guest pass invite right now — an admin has been notified."
    )
    assert any(
        "`/guestpass` for <@123> failed at Wizarr" in m for m in fake_notifier.admin_messages
    )


async def test_guestpass_scenario3_existing_account_activates_and_updates_wizarr(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    await repository.create_invitation(
        discord_user_id="123",
        wizarr_invite_id="55",
        status="used",
        source="command",
        used_by="<User 6>",
    )
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    result = await access.guestpass(
        make_target(), timedelta(hours=1), reason="trial", actor="admin"
    )
    expires_at = (fake_clock.now() + timedelta(hours=1)).isoformat(timespec="seconds")
    assert result.ok is True
    assert expires_at in result.user_facing
    gp = await repository.get_active_guestpass("123")
    assert gp is not None
    assert gp["status"] == "active"
    assert gp["jellyfin_user_id"] == "jf-1"
    assert gp["expires_at"] == expires_at
    assert gp["duration_seconds"] == 3600
    assert gp["action"] == "disable"
    assert fakes.wizarr.expiry_calls == [(6, expires_at)]
    assert fakes.jellyfin.updated_policies == []
    assert any(expires_at in dm["text"] for dm in fake_notifier.dms)
    assert any("Guest pass for <@123>" in m for m in fake_notifier.admin_messages)
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.guestpass.granted"]
    assert events[0]["data"] == {
        "discord": {
            "id": "123",
            "username": "alice",
            "display_name": "Alice",
            "roles": [],
        },
        "jellyfin_user_id": "jf-1",
        "expires_at": expires_at,
        "action": "disable",
    }


async def test_guestpass_scenario3_rerun_replaces_expiry_single_row(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    first = await access.guestpass(make_target(), timedelta(hours=1))
    assert first.ok is True
    old = await repository.get_active_guestpass("123")
    assert old is not None
    fake_clock.advance(minutes=10)
    second = await access.guestpass(make_target(), timedelta(hours=5))
    assert second.ok is True
    gp = await repository.get_active_guestpass("123")
    assert gp is not None
    assert gp["id"] == old["id"]
    assert gp["duration_seconds"] == 18000
    assert gp["expires_at"] == (fake_clock.now() + timedelta(hours=5)).isoformat(timespec="seconds")
    assert len(await repository.list_active_guestpasses()) == 1


async def test_guestpass_scenario3_reenables_after_expired_disable(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    expired = await repository.upsert_active_guestpass(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        duration_seconds=3600,
        expires_at="2026-01-01T11:00:00+00:00",
        action="disable",
        status="active",
    )
    await repository.finish_guestpass(
        expired["id"], status="expired", ended_at="2026-01-01T11:00:00+00:00"
    )
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": True, "Keep": 1}
    result = await access.guestpass(make_target(), timedelta(hours=1))
    assert result.ok is True
    assert fakes.jellyfin.updated_policies[-1] == (
        "jf-1",
        {"IsDisabled": False, "Keep": 1},
    )
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "mapped"


async def test_guestpass_scenario3_respects_active_suspension(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        starts_at="2026-01-01T00:00:00+00:00",
        ends_at="2026-02-01T00:00:00+00:00",
    )
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": True}
    result = await access.guestpass(make_target(), timedelta(hours=1))
    assert result.ok is True
    assert fakes.jellyfin.updated_policies == []
    gp = await repository.get_active_guestpass("123")
    assert gp is not None and gp["status"] == "active"


async def test_guestpass_inflight_used_invite_uses_scenario3_active(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await repository.upsert_user(
        discord_user_id="123",
        discord_username="alice",
        discord_display_name="Alice",
        status="used",
        source="command",
        jellyfin_user_id="jf-inflight",
    )
    await repository.create_invitation(
        discord_user_id="123",
        wizarr_invite_id="55",
        status="used",
        source="command",
        used_by="<User 6>",
    )
    fakes.jellyfin.policies["jf-inflight"] = {"IsDisabled": False}
    fakes.wizarr.create_result = {"id": 66, "code": "c66", "url": "/j/c66"}
    result = await access.guestpass(make_target(), timedelta(hours=1))
    assert result.ok is True
    assert fakes.wizarr.create_calls == []
    gp = await repository.get_active_guestpass("123")
    assert gp is not None
    assert gp["status"] == "active"
    assert gp["jellyfin_user_id"] == "jf-inflight"
    assert gp["expires_at"] == (fake_clock.now() + timedelta(hours=1)).isoformat(timespec="seconds")
    assert fakes.wizarr.expiry_calls == [
        (6, (fake_clock.now() + timedelta(hours=1)).isoformat(timespec="seconds"))
    ]
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "used"
    assert any(
        e["type"] == "user.guestpass.granted" and e["data"]["jellyfin_user_id"] == "jf-inflight"
        for e in await _events(repository)
    )


async def test_guestpass_scenario3_wizarr_expiry_failure_is_non_fatal(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    await repository.create_invitation(
        discord_user_id="123", wizarr_invite_id="55", status="used", used_by="<User 6>"
    )
    fakes.wizarr.expiry_error = ApiError("expiry unsupported", status=404)
    result = await access.guestpass(make_target(), timedelta(hours=1))
    assert result.ok is True


# ---- reconciliation & maintenance ----


async def test_reconcile_access_early_returns_and_precedence(
    repository, fake_notifier, fakes, access
) -> None:
    await access.reconcile_access("missing")
    assert fakes.jellyfin.policies == {}

    await _seed_mapped_user(repository, uid="2", status="kicked")
    await access.reconcile_access("2")
    assert fakes.jellyfin.policies == {}

    await _seed_mapped_user(repository, uid="3", jf_id=None)
    await access.reconcile_access("3")
    assert fakes.jellyfin.policies == {}

    await _seed_mapped_user(repository, uid="4")
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    await repository.upsert_active_suspension(
        discord_user_id="4",
        jellyfin_user_id="jf-1",
        ends_at="2026-02-01T00:00:00+00:00",
    )
    await repository.upsert_active_guestpass(
        discord_user_id="4",
        jellyfin_user_id="jf-1",
        duration_seconds=3600,
        expires_at="2026-02-01T00:00:00+00:00",
        status="active",
    )
    await access.reconcile_access("4")
    assert fakes.jellyfin.policies["jf-1"]["IsDisabled"] is True

    # Already in desired state is a no-op.
    await access.reconcile_access("4")
    assert len(fakes.jellyfin.updated_policies) == 1


async def test_reconcile_access_guestpass_expired_disable_and_not_disable(
    repository, fake_notifier, fakes, access
) -> None:
    await _seed_mapped_user(repository, uid="5")
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    expired = await repository.upsert_active_guestpass(
        discord_user_id="5",
        jellyfin_user_id="jf-1",
        duration_seconds=3600,
        expires_at="2026-01-01T11:00:00+00:00",
        action="disable",
        status="active",
    )
    await repository.finish_guestpass(
        expired["id"], status="expired", ended_at="2026-01-01T11:00:00+00:00"
    )
    await access.reconcile_access("5")
    assert fakes.jellyfin.policies["jf-1"]["IsDisabled"] is True

    await repository.upsert_active_guestpass(
        discord_user_id="5",
        jellyfin_user_id="jf-1",
        duration_seconds=3600,
        expires_at="2026-01-01T12:00:00+00:00",
        action="disable",
        status="active",
    )
    await access.reconcile_access("5")
    assert fakes.jellyfin.policies["jf-1"]["IsDisabled"] is False


async def test_reconcile_access_errors_notify_admin(
    repository, fake_notifier, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    fakes.jellyfin.get_policy_errors["jf-1"] = ApiError("gone", status=404)
    await access.reconcile_access("123")
    assert fakes.jellyfin.updated_policies == []

    fakes.jellyfin.get_policy_errors["jf-1"] = ApiError("denied", status=403)
    await access.reconcile_access("123")
    assert any("Could not check Jellyfin access state" in m for m in fake_notifier.admin_messages)

    fakes.jellyfin.get_policy_errors.clear()
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        ends_at="2026-02-01T00:00:00+00:00",
    )
    fakes.jellyfin.update_policy_errors["jf-1"] = ApiError("denied", status=403)
    await access.reconcile_access("123")
    assert any("Could not update Jellyfin access" in m for m in fake_notifier.admin_messages)

    fakes.jellyfin.update_policy_errors["jf-1"] = ApiError("error", status=500)
    await access.reconcile_access("123")


async def test_maintenance_suspension_expiry_restores_policy(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        starts_at="2026-01-01T10:00:00+00:00",
        ends_at="2026-01-01T12:00:00+00:00",
        original_disabled=False,
        reason="test",
    )
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": True, "Concurrent": "yes"}
    # Future suspension is not touched.
    await repository.upsert_active_suspension(
        discord_user_id="999",
        jellyfin_user_id="jf-2",
        ends_at="2026-02-01T00:00:00+00:00",
    )
    await access.run_maintenance()
    assert fakes.jellyfin.updated_policies[-1] == (
        "jf-1",
        {"IsDisabled": False, "Concurrent": "yes"},
    )
    assert await repository.get_active_suspension("123") is None
    assert await repository.get_active_suspension("999") is not None
    assert any("restored" in dm["text"] for dm in fake_notifier.dms)
    assert any("Suspension ended" in msg for msg in fake_notifier.admin_messages)
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.unsuspended"]
    assert events[0]["data"]["until"] == "2026-01-01T12:00:00+00:00"


async def test_maintenance_suspension_restore_does_not_override_guestpass_disable(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        starts_at="2026-01-01T10:00:00+00:00",
        ends_at="2026-01-01T12:00:00+00:00",
        original_disabled=False,
    )
    expired = await repository.upsert_active_guestpass(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        duration_seconds=60,
        expires_at="2026-01-01T11:00:00+00:00",
        action="disable",
        status="active",
    )
    await repository.finish_guestpass(
        expired["id"], status="expired", ended_at="2026-01-01T11:00:00+00:00"
    )
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    await access.run_maintenance()
    assert fakes.jellyfin.policies["jf-1"]["IsDisabled"] is True
    assert await repository.get_active_suspension("123") is None
    # End-first + single reconcile produces one policy POST with IsDisabled=True.
    assert fakes.jellyfin.updated_policies == [("jf-1", {"IsDisabled": True})]


async def test_maintenance_suspension_kicked_user_skips_jellyfin(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository, status="kicked")
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        ends_at="2026-01-01T12:00:00+00:00",
    )
    await access.run_maintenance()
    assert fakes.jellyfin.updated_policies == []
    assert fakes.jellyfin.policies == {}
    assert await repository.get_active_suspension("123") is None
    assert not any(dm["discord_id"] == "123" for dm in fake_notifier.dms)
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.unsuspended"]


async def test_maintenance_guestpass_expiry_disable(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    gp = await repository.upsert_active_guestpass(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        duration_seconds=3600,
        expires_at="2026-01-01T12:00:00+00:00",
        action="disable",
        status="active",
    )
    # Future guestpass is untouched.
    await repository.upsert_active_guestpass(
        discord_user_id="456",
        jellyfin_user_id="jf-2",
        duration_seconds=3600,
        expires_at="2026-02-01T00:00:00+00:00",
        action="disable",
        status="active",
    )
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    await access.run_maintenance()
    row = await repository.get_latest_guestpass("123")
    assert row is not None
    assert row["status"] == "expired"
    assert row["ended_at"] == fake_clock.iso()
    assert fakes.jellyfin.policies["jf-1"]["IsDisabled"] is True
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "mapped"
    assert any("guest pass has expired" in dm["text"].lower() for dm in fake_notifier.dms)
    assert any("Guest pass expired" in msg for msg in fake_notifier.admin_messages)
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.guestpass.expired"]
    assert events[0]["data"] == {
        "discord": {
            "id": "123",
            "username": "alice",
            "display_name": "Alice",
            "roles": [],
        },
        "jellyfin_user_id": "jf-1",
        "expires_at": "2026-01-01T12:00:00+00:00",
        "action": "disable",
    }
    other = await repository.get_active_guestpass("456")
    assert other is not None and other["status"] == "active"
    del gp


async def test_maintenance_guestpass_expiry_delete(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(guestpass_expiry_action="delete")
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    access, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await _seed_mapped_user(repository)
    used_inv = await repository.create_invitation(
        discord_user_id="123",
        wizarr_invite_id="55",
        status="used",
        source="command",
        used_by="alice",
    )
    await repository.upsert_active_guestpass(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        duration_seconds=3600,
        expires_at="2026-01-01T12:00:00+00:00",
        action="delete",
        status="active",
    )
    await access.run_maintenance()
    assert fakes.jellyfin.deleted == ["jf-1"]
    inv_row = await repository.get_invitation_by_id(used_inv["id"])
    assert inv_row is not None and inv_row["status"] == "deleted"
    assert fakes.seerr.deleted == ["7"]
    assert fakes.questorr.deleted == ["123"]
    gp = await repository.get_latest_guestpass("123")
    assert gp is not None and gp["status"] == "expired"
    user = await repository.get_user("123")
    assert user is not None
    assert user["status"] == "guestpass_expired"
    assert user["jellyfin_user_id"] is None
    assert user["seerr_user_id"] is None
    assert any("account has been removed" in dm["text"] for dm in fake_notifier.dms)
    assert any("accounts deleted" in msg for msg in fake_notifier.admin_messages)
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.guestpass.expired"]
    assert events[0]["data"]["action"] == "delete"
    assert events[0]["data"]["jellyfin_user_id"] == "jf-1"


async def test_maintenance_guestpass_delete_tolerates_404_and_find_fallback(
    make_settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    settings = make_settings(guestpass_expiry_action="delete")
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    access, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await _seed_mapped_user(repository, seerr_id=None)
    await repository.upsert_active_guestpass(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        duration_seconds=3600,
        expires_at="2026-01-01T12:00:00+00:00",
        action="delete",
        status="active",
    )
    fakes.jellyfin.delete_user_errors["jf-1"] = ApiError("gone", status=404)
    fakes.seerr.find_map["jf-1"] = {"id": 91}
    fakes.questorr.delete_errors["123"] = ApiError("gone", status=404)
    await access.run_maintenance()
    assert fakes.seerr.deleted == ["91"]
    gp = await repository.get_latest_guestpass("123")
    assert gp is not None and gp["status"] == "expired"


# ---- /unblock ----


async def test_unblock_not_blocklisted_and_success(repository, fake_notifier, access) -> None:
    not_blocked = await access.unblock(make_target())
    assert not_blocked.ok is True
    assert not_blocked.user_facing == "User was not blocklisted."
    assert await _events(repository) == []

    await repository.add_blocklist("123", "alice", "spam", "admin", "2026-01-01T00:00:00+00:00")
    removed = await access.unblock(make_target(), actor="admin2")
    assert removed.ok is True
    assert removed.user_facing == "Unblocked alice (media accounts are not restored)."
    assert await repository.is_blocklisted("123") is False
    assert any("Unblocked <@123>" in msg for msg in fake_notifier.admin_messages)
    events = await _events(repository)
    assert [e["type"] for e in events] == ["user.unblocked"]
    assert events[0]["data"]["by"] == "admin2"
    assert events[0]["data"]["reason"] == ""


# ---- review regression tests ----


async def test_guestpass_gate_block_preserves_existing_pending_invitation(
    settings, repository, fake_notifier, fake_clock, fakes
) -> None:
    hooks, _ = make_webhooks(
        repository,
        fake_notifier,
        fake_clock,
        hooks=[_gate_hook(gate_failure="block")],
        responses=[DeliveryResponse(ok=False, status=500, text="", error="HTTP 500: down")],
    )
    access, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    old = await _seed_pending_invite(repository)
    result = await access.guestpass(make_target(), timedelta(hours=1))
    assert result.ok is False
    assert result.summary == "onboarding gate blocked"
    assert fakes.wizarr.deleted_invitations == []
    assert fakes.wizarr.create_calls == []
    old_row = await repository.get_invitation_by_id(old["id"])
    assert old_row is not None
    assert old_row["status"] == "pending"
    assert await repository.get_latest_guestpass("123") is None
    assert [e["type"] for e in await _events(repository)] == ["onboarding.requested"]


async def test_guestpass_refuses_blocklisted_and_kicked_or_expired_users(
    repository, fake_notifier, fakes, access
) -> None:
    await repository.add_blocklist("123", "alice", "x", "admin", "2026-01-01T00:00:00+00:00")
    blocked = await access.guestpass(make_target(), timedelta(hours=1))
    assert blocked.ok is False
    assert blocked.summary == "user is blocklisted"
    assert blocked.user_facing == "User is blocklisted; run /unblock first."
    assert fakes.wizarr.create_calls == []

    await repository.remove_blocklist("123")
    await repository.upsert_user(discord_user_id="123", status="kicked")
    kicked = await access.guestpass(make_target(), timedelta(hours=1))
    assert kicked.ok is False
    assert kicked.summary == "User must be re-invited first"
    assert "re-invite them first" in kicked.user_facing

    await repository.upsert_user(discord_user_id="123", status="guestpass_expired")
    expired = await access.guestpass(make_target(), timedelta(hours=1))
    assert expired.ok is False
    assert expired.summary == "User must be re-invited first"
    assert fakes.wizarr.create_calls == []


async def test_kick_aborts_when_blocklist_persistence_fails(
    repository, fake_notifier, fakes, access, monkeypatch
) -> None:
    await _seed_mapped_user(repository)

    async def fail_add(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(repository, "add_blocklist", fail_add)
    result = await access.kick(make_target(), confirm=True)
    assert result.ok is False
    assert result.summary.startswith("Kick aborted for alice")
    assert [step.name for step in result.steps] == ["blocklist"]
    assert result.steps[0].ok is False
    assert result.user_facing == result.summary
    assert fake_notifier.kicked == []
    assert fakes.jellyfin.deleted == []
    assert fakes.wizarr.deleted_invitations == []
    assert fakes.questorr.deleted == []
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "mapped"
    assert await _events(repository) == []
    assert any("Kick aborted for alice" in m for m in fake_notifier.admin_messages)


async def test_kick_blocklist_webhook_failure_does_not_fail_blocklist_step(
    repository, fake_notifier, fakes, access, monkeypatch
) -> None:
    await _seed_mapped_user(repository)
    original_emit = access.webhooks.emit

    async def failing_emit(event_type, data):
        if event_type == "user.blocklisted":
            raise RuntimeError("webhook failed")
        return await original_emit(event_type, data)

    monkeypatch.setattr(access.webhooks, "emit", failing_emit)
    result = await access.kick(make_target(), confirm=True)
    assert result.ok is True
    steps = {step.name: step for step in result.steps}
    assert steps["blocklist"].ok is True
    assert await repository.is_blocklisted("123") is True
    assert fake_notifier.kicked == ["123"]
    user = await repository.get_user("123")
    assert user is not None and user["status"] == "kicked"
    assert [e["type"] for e in await _events(repository)] == ["user.kicked"]


async def test_kick_marks_used_invitation_deleted(repository, fake_notifier, fakes, access) -> None:
    await _seed_mapped_user(repository)
    used = await repository.create_invitation(
        discord_user_id="123",
        wizarr_invite_id="44",
        invite_code="c44",
        status="used",
        source="command",
        used_by="alice",
    )
    result = await access.kick(make_target(), confirm=True)
    assert result.ok is True
    row = await repository.get_invitation_by_id(used["id"])
    assert row is not None and row["status"] == "deleted"


async def test_unsuspend_cas_loss_returns_already_ended(
    repository, fake_notifier, fakes, access, monkeypatch
) -> None:
    await _seed_mapped_user(repository)
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        ends_at="2026-02-01T00:00:00+00:00",
    )

    async def lost_cas(*args, **kwargs):
        return False

    reconciled: list[str] = []

    async def fake_reconcile(uid: str) -> None:
        reconciled.append(uid)

    monkeypatch.setattr(repository, "end_suspension_if_active", lost_cas)
    monkeypatch.setattr(access, "reconcile_access", fake_reconcile)
    result = await access.unsuspend(make_target())
    assert result.ok is False
    assert result.summary == "Suspension was already ended"
    assert result.user_facing == "Suspension was already ended."
    assert reconciled == []
    assert fake_notifier.dms == []
    assert await _events(repository) == []
    assert await repository.get_active_suspension("123") is not None


async def test_maintenance_cas_loss_skips_side_effects(
    repository, fake_notifier, fakes, access, monkeypatch
) -> None:
    await _seed_mapped_user(repository, uid="123", jf_id="jf-1")
    await _seed_mapped_user(
        repository, uid="456", username="bob", display="Bob", jf_id="jf-2", seerr_id="8"
    )
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        ends_at="2026-01-01T12:00:00+00:00",
    )
    await repository.upsert_active_guestpass(
        discord_user_id="456",
        jellyfin_user_id="jf-2",
        duration_seconds=60,
        expires_at="2026-01-01T12:00:00+00:00",
        action="disable",
        status="active",
    )

    async def lost_cas(*args, **kwargs):
        return False

    reconciled: list[str] = []

    async def fake_reconcile(uid: str) -> None:
        reconciled.append(uid)

    monkeypatch.setattr(repository, "end_suspension_if_due", lost_cas)
    monkeypatch.setattr(repository, "finish_guestpass_if_due", lost_cas)
    monkeypatch.setattr(access, "reconcile_access", fake_reconcile)
    await access.run_maintenance()
    assert reconciled == []
    assert fakes.jellyfin.updated_policies == []
    assert fakes.jellyfin.deleted == []
    assert fake_notifier.dms == []
    assert await _events(repository) == []
    assert await repository.get_active_suspension("123") is not None
    assert await repository.get_active_guestpass("456") is not None


async def test_cancel_pending_invitation_leaves_row_pending_on_wizarr_failure(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    old = await _seed_pending_invite(repository)
    fakes.wizarr.delete_invitation_error = ApiError("wizarr down", status=500)
    result = await access.guestpass(make_target(), timedelta(hours=1))
    assert result.ok is True
    row = await repository.get_invitation_by_id(old["id"])
    assert row is not None
    assert row["status"] == "pending"


async def test_suspend_rerun_preserves_reason_and_creator_when_empty(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    assert (
        await access.suspend(
            make_target(), timedelta(hours=2), reason="first reason", actor="admin1"
        )
    ).ok
    fake_clock.advance(hours=1)
    assert (await access.suspend(make_target(), timedelta(hours=1))).ok
    susp = await repository.get_active_suspension("123")
    assert susp is not None
    assert susp["reason"] == "first reason"
    assert susp["created_by"] == "admin1"
    assert susp["ends_at"] == (fake_clock.now() + timedelta(hours=1)).isoformat(timespec="seconds")


async def test_guestpass_link_existing_mapped_resolves_account_uses_scenario3(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository, jf_id=None, jf_username="alice-jf", seerr_id="7")
    fakes.jellyfin.users = [{"Id": "jf-link", "Name": "alice-jf"}]
    fakes.jellyfin.policies["jf-link"] = {"IsDisabled": False}
    result = await access.guestpass(make_target(), timedelta(hours=2))
    assert result.ok is True
    assert fakes.wizarr.create_calls == []
    gp = await repository.get_active_guestpass("123")
    assert gp is not None
    assert gp["status"] == "active"
    assert gp["jellyfin_user_id"] == "jf-link"
    assert gp["expires_at"] == (fake_clock.now() + timedelta(hours=2)).isoformat(timespec="seconds")
    user = await repository.get_user("123")
    assert user is not None
    assert user["jellyfin_user_id"] == "jf-link"
    assert any(
        e["type"] == "user.guestpass.granted" and e["data"]["jellyfin_user_id"] == "jf-link"
        for e in await _events(repository)
    )


async def test_guestpass_link_existing_mapped_without_account_refused(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository, jf_id=None, jf_username="missing-jf", seerr_id="7")
    fakes.jellyfin.users = []
    result = await access.guestpass(make_target(), timedelta(hours=1))
    assert result.ok is False
    assert result.summary == "No Jellyfin account"
    assert result.user_facing == ("No Jellyfin account found for this user; re-invite them first.")
    assert fakes.wizarr.create_calls == []
    assert await repository.get_latest_guestpass("123") is None
    assert await _events(repository) == []


async def test_suspend_rerun_reasserts_disabled_via_reconcile(
    repository, fake_notifier, fake_clock, fakes, access
) -> None:
    await _seed_mapped_user(repository)
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    assert (await access.suspend(make_target(), timedelta(hours=2))).ok is True
    assert fakes.jellyfin.policies["jf-1"]["IsDisabled"] is True
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False, "Drift": True}
    result = await access.suspend(make_target(), timedelta(hours=1))
    assert result.ok is True
    assert fakes.jellyfin.policies["jf-1"] == {"IsDisabled": True, "Drift": True}
    assert len(fakes.jellyfin.updated_policies) == 2


@pytest.mark.parametrize(
    ("stored_locale", "seed_row", "expected_dm", "expected_admin"),
    [
        (
            SYNTH_A,
            True,
            f"[{PREFIX_A}] gp expired disabled",
            f"[{PREFIX_B}] admin gp disabled <@123>",
        ),
        (
            None,
            True,
            f"[{PREFIX_B}] gp expired disabled",
            f"[{PREFIX_B}] admin gp disabled <@123>",
        ),
        (
            None,
            False,
            f"[{PREFIX_B}] gp expired disabled",
            f"[{PREFIX_B}] admin gp disabled <@123>",
        ),
    ],
)
async def test_maintenance_guestpass_expiry_disable_locale_selection(
    make_settings,
    repository,
    fake_notifier,
    fake_clock,
    fakes,
    monkeypatch,
    stored_locale: str | None,
    seed_row: bool,
    expected_dm: str,
    expected_admin: str,
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale=SYNTH_B, default_locale=SYNTH_A)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    if seed_row:
        await _seed_mapped_user(repository)
        if stored_locale is not None:
            await repository.upsert_user(discord_user_id="123", locale=stored_locale)
    await repository.upsert_active_guestpass(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        duration_seconds=3600,
        expires_at="2026-01-01T12:00:00+00:00",
        action="disable",
        status="active",
    )
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}
    await service.run_maintenance()

    dms = [dm["text"] for dm in fake_notifier.dms if dm["discord_id"] == "123"]
    assert dms, "guestpass expiry DM was not sent"
    assert any(expected_dm in text for text in dms)
    assert not any("{{" in text or "bot." in text for text in dms)
    assert any(expected_admin in msg for msg in fake_notifier.admin_messages)
    assert not any(f"[{PREFIX_A}] admin" in msg for msg in fake_notifier.admin_messages)


@pytest.mark.parametrize(
    ("stored_locale", "seed_row", "expected_dm"),
    [
        (SYNTH_A, True, f"[{PREFIX_A}] gp expired removed"),
        (None, True, f"[{PREFIX_B}] gp expired removed"),
        (None, False, f"[{PREFIX_B}] gp expired removed"),
    ],
)
async def test_maintenance_guestpass_expiry_delete_locale_selection(
    make_settings,
    repository,
    fake_notifier,
    fake_clock,
    fakes,
    monkeypatch,
    stored_locale: str | None,
    seed_row: bool,
    expected_dm: str,
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(
        discord_locale=SYNTH_B,
        default_locale=SYNTH_A,
        guestpass_expiry_action="delete",
    )
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    if seed_row:
        await _seed_mapped_user(repository)
        if stored_locale is not None:
            await repository.upsert_user(discord_user_id="123", locale=stored_locale)
    await repository.upsert_active_guestpass(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        duration_seconds=3600,
        expires_at="2026-01-01T12:00:00+00:00",
        action="delete",
        status="active",
    )
    await service.run_maintenance()

    dms = [dm["text"] for dm in fake_notifier.dms if dm["discord_id"] == "123"]
    assert dms, "guestpass expiry DM was not sent"
    assert any(expected_dm in text for text in dms)
    assert not any("{{" in text or "bot." in text for text in dms)
    assert any(
        f"[{PREFIX_B}] admin gp deleted <@123>" in msg for msg in fake_notifier.admin_messages
    )
    assert not any(f"[{PREFIX_A}] admin" in msg for msg in fake_notifier.admin_messages)


@pytest.mark.parametrize(
    ("stored_locale", "seed_row", "expected_dm"),
    [
        (SYNTH_A, True, f"[{PREFIX_A}] restored"),
        (None, True, f"[{PREFIX_B}] restored"),
        (None, False, f"[{PREFIX_B}] restored"),
    ],
)
async def test_maintenance_suspension_ended_locale_selection(
    make_settings,
    repository,
    fake_notifier,
    fake_clock,
    fakes,
    monkeypatch,
    stored_locale: str | None,
    seed_row: bool,
    expected_dm: str,
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale=SYNTH_B, default_locale=SYNTH_A)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    if seed_row:
        await _seed_mapped_user(repository)
        if stored_locale is not None:
            await repository.upsert_user(discord_user_id="123", locale=stored_locale)
    await repository.upsert_active_suspension(
        discord_user_id="123",
        jellyfin_user_id="jf-1",
        starts_at="2026-01-01T10:00:00+00:00",
        ends_at="2026-01-01T12:00:00+00:00",
        original_disabled=False,
    )
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": True}
    await service.run_maintenance()

    dms = [dm["text"] for dm in fake_notifier.dms if dm["discord_id"] == "123"]
    assert dms, "suspension-ended DM was not sent"
    assert any(expected_dm in text for text in dms)
    assert not any("{{" in text or "bot." in text for text in dms)
    assert any(
        f"[{PREFIX_B}] suspension ended <@123>" in msg for msg in fake_notifier.admin_messages
    )
    assert not any(f"[{PREFIX_A}] admin" in msg for msg in fake_notifier.admin_messages)


async def test_kick_preview_uses_explicit_locale_and_discord_default(
    make_settings, repository, fake_notifier, fake_clock, fakes, monkeypatch
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale=SYNTH_B, default_locale=SYNTH_A)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, hooks)

    explicit = await service.kick(make_target(), locale=SYNTH_A)
    assert explicit.summary == f"[{PREFIX_A}] kick preview summary"
    assert explicit.user_facing == f"[{PREFIX_A}] kick preview"
    default = await service.kick(make_target())
    assert default.summary == f"[{PREFIX_B}] kick preview summary"


async def test_suspend_dm_uses_target_locale_not_interaction_locale(
    make_settings, repository, fake_notifier, fake_clock, fakes, monkeypatch
) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(discord_locale=SYNTH_B, default_locale=SYNTH_A)
    hooks, _ = make_webhooks(repository, fake_notifier, fake_clock)
    service, _ = _make_access(settings, repository, fake_notifier, fake_clock, fakes, hooks)
    await _seed_mapped_user(repository)
    await repository.upsert_user(discord_user_id="123", locale=SYNTH_A)
    fakes.jellyfin.policies["jf-1"] = {"IsDisabled": False}

    result = await service.suspend(make_target(), timedelta(hours=2), locale=SYNTH_B)
    assert result.ok is True
    assert result.summary.startswith(f"[{PREFIX_B}] suspended alice")
    dms = [dm["text"] for dm in fake_notifier.dms if dm["discord_id"] == "123"]
    assert any(text.startswith(f"[{PREFIX_A}] suspended") for text in dms)
    assert any(f"[{PREFIX_B}] suspended <@123>" in msg for msg in fake_notifier.admin_messages)
