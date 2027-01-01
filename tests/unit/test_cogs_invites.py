from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import app_commands

from tests.conftest import FakeInteraction, FakeMember
from usherr.cogs import ephemeral_text, is_guild_admin, to_target_user
from usherr.cogs.invites import InvitesCog
from usherr.models import OperationResult, StepResult, TargetUser


def _bot(settings, *, onboarding=None, notifier=None) -> SimpleNamespace:
    onboarding = onboarding or MagicMock()
    onboarding.handle_invite = AsyncMock(
        return_value=OperationResult(ok=True, summary="done", user_facing="Sent! Check your DMs.")
    )
    onboarding.link_existing = AsyncMock(
        return_value=OperationResult(ok=True, summary="linked", user_facing="Linked!")
    )
    notifier = notifier or MagicMock()
    notifier.notify_admin = AsyncMock()
    return SimpleNamespace(settings=settings, onboarding=onboarding, notifier=notifier)


def test_invite_and_link_existing_decorators() -> None:
    cmd = InvitesCog.invite
    assert isinstance(cmd, app_commands.Command)
    assert cmd.name == "invite"
    assert cmd.guild_only is True
    params = {p.name: p for p in cmd.parameters}
    assert "user" in params
    assert "admin only" in (params["user"].description or "")

    link = InvitesCog.link_existing
    assert isinstance(link, app_commands.Command)
    assert link.name == "link-existing"
    assert link.guild_only is True
    assert link.default_permissions is not None
    assert link.default_permissions.manage_guild is True
    assert {p.name for p in link.parameters} == {"member", "seerr_user"}


def test_shared_helpers() -> None:
    member = FakeMember(
        id=42,
        name="alice",
        display_name="",
        roles=(1, 2),
        in_guild=False,
        bot=True,
        manage_guild=False,
        administrator=True,
    )
    target = to_target_user(member)
    assert target == TargetUser(
        discord_id="42",
        username="alice",
        display_name="alice",
        roles=(1, 2),
        in_guild=False,
        is_bot=True,
    )
    interaction = FakeInteraction(member)
    assert is_guild_admin(interaction) is True
    normal = FakeMember(manage_guild=False, administrator=False)
    assert is_guild_admin(FakeInteraction(normal)) is False

    result = OperationResult(
        ok=False,
        summary="Summary",
        steps=(StepResult("step", False, "detail"),),
        user_facing="",
    )
    assert ephemeral_text(result) == "Summary\n- step: failed (detail)"
    long_result = OperationResult(ok=True, summary="ok", user_facing="x" * 2500)
    assert len(ephemeral_text(long_result)) == 1900


async def test_invite_self_serve_calls_service_and_ephemeral(make_settings, monkeypatch) -> None:
    settings = make_settings()
    bot = _bot(settings)
    cog = InvitesCog(bot)  # type: ignore[arg-type]
    user = FakeMember(id=123, name="alice", display_name="Alice", roles=(7, 8))
    interaction = FakeInteraction(user, channel_id=555)

    await InvitesCog.invite.callback(cog, interaction, None)

    assert interaction.response.deferred == [{"ephemeral": True, "thinking": True}]
    bot.onboarding.handle_invite.assert_awaited_once()
    args, kwargs = bot.onboarding.handle_invite.await_args
    assert args == (
        TargetUser(
            discord_id="123",
            username="alice",
            display_name="Alice",
            roles=(7, 8),
        ),
    )
    assert kwargs == {"admin_mode": False, "is_admin": False, "channel_id": 555}
    assert interaction.followup.messages == [
        {"content": "Sent! Check your DMs.", "ephemeral": True}
    ]


async def test_invite_admin_target_requires_manage_guild_and_passes_admin_mode(
    make_settings,
) -> None:
    settings = make_settings(self_serve=False, invites_channel_id=999)
    bot = _bot(settings)
    cog = InvitesCog(bot)  # type: ignore[arg-type]
    target = FakeMember(id=456, name="bob", display_name="Bob")
    admin = FakeMember(id=1, name="admin", manage_guild=True)
    interaction = FakeInteraction(admin, channel_id=1)

    await InvitesCog.invite.callback(cog, interaction, target)

    args, kwargs = bot.onboarding.handle_invite.await_args
    assert args[0].discord_id == "456"
    assert kwargs == {"admin_mode": True, "is_admin": True, "channel_id": 1}
    assert interaction.followup.messages[-1]["ephemeral"] is True

    non_admin = FakeMember(id=2, name="member", manage_guild=False, administrator=False)
    interaction2 = FakeInteraction(non_admin)
    bot.onboarding.handle_invite.reset_mock()
    await InvitesCog.invite.callback(cog, interaction2, target)
    bot.onboarding.handle_invite.assert_not_awaited()
    assert interaction2.followup.messages == [
        {
            "content": "You need the Manage Server permission to invite another member.",
            "ephemeral": True,
        }
    ]


async def test_invite_administrator_permission_counts_as_admin(make_settings) -> None:
    settings = make_settings()
    bot = _bot(settings)
    cog = InvitesCog(bot)  # type: ignore[arg-type]
    admin = FakeMember(id=1, name="owner", administrator=True)
    interaction = FakeInteraction(admin)
    await InvitesCog.invite.callback(cog, interaction, FakeMember(id=9, name="bob"))
    args, kwargs = bot.onboarding.handle_invite.await_args
    assert kwargs["admin_mode"] is True and kwargs["is_admin"] is True


async def test_invite_admin_gate_block_failure_text_reaches_followup(
    make_settings,
) -> None:
    settings = make_settings()
    bot = _bot(settings)
    bot.onboarding.handle_invite = AsyncMock(
        return_value=OperationResult(
            ok=False,
            summary="onboarding gate blocked",
            user_facing="Onboarding is temporarily unavailable — an admin has been notified.",
        )
    )
    cog = InvitesCog(bot)  # type: ignore[arg-type]
    admin = FakeMember(id=1, name="admin", manage_guild=True)
    interaction = FakeInteraction(admin)
    await InvitesCog.invite.callback(cog, interaction, FakeMember(id=9, name="bob"))
    assert interaction.followup.messages == [
        {
            "content": "Onboarding is temporarily unavailable — an admin has been notified.",
            "ephemeral": True,
        }
    ]


async def test_invite_unexpected_exception_notifies_admin(make_settings) -> None:
    settings = make_settings()
    bot = _bot(settings)
    bot.onboarding.handle_invite = AsyncMock(side_effect=RuntimeError("boom"))
    cog = InvitesCog(bot)  # type: ignore[arg-type]
    interaction = FakeInteraction(FakeMember(id=123))

    await InvitesCog.invite.callback(cog, interaction, None)

    bot.notifier.notify_admin.assert_awaited_once()
    assert "`/invite` failed" in bot.notifier.notify_admin.await_args.args[0]
    assert "boom" in bot.notifier.notify_admin.await_args.args[0]
    assert interaction.followup.messages[-1]["ephemeral"] is True
    assert "Something went wrong" in interaction.followup.messages[-1]["content"]


async def test_link_existing_delegates_and_reports(make_settings) -> None:
    settings = make_settings()
    bot = _bot(settings)
    cog = InvitesCog(bot)  # type: ignore[arg-type]
    member = FakeMember(id=777, name="carol", display_name="Carol", roles=(3,))
    interaction = FakeInteraction(FakeMember(id=1, name="admin"), channel_id=222)

    await InvitesCog.link_existing.callback(cog, interaction, member, "carol@example.test")

    assert interaction.response.deferred == [{"ephemeral": True, "thinking": True}]
    args, kwargs = bot.onboarding.link_existing.await_args
    assert args[0].discord_id == "777"
    assert args[0].username == "carol"
    assert args[0].roles == (3,)
    assert args[1] == "carol@example.test"
    assert kwargs == {"actor": "admin"}
    assert interaction.followup.messages == [{"content": "Linked!", "ephemeral": True}]


async def test_link_existing_unexpected_exception_notifies_admin(make_settings) -> None:
    settings = make_settings()
    bot = _bot(settings)
    bot.onboarding.link_existing = AsyncMock(side_effect=RuntimeError("link boom"))
    cog = InvitesCog(bot)  # type: ignore[arg-type]
    interaction = FakeInteraction(FakeMember(id=1, name="admin"))

    await InvitesCog.link_existing.callback(cog, interaction, FakeMember(id=2, name="bob"), "bob")

    bot.notifier.notify_admin.assert_awaited_once()
    assert "`/link-existing` failed" in bot.notifier.notify_admin.await_args.args[0]
    assert "Something went wrong" in interaction.followup.messages[-1]["content"]


@pytest.mark.parametrize("needs_intent", [True, False])
def test_helper_rejects_non_admin(needs_intent: bool) -> None:
    user = FakeMember(manage_guild=needs_intent)
    assert is_guild_admin(FakeInteraction(user)) is needs_intent
