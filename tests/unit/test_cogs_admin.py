from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import app_commands

from tests.conftest import FakeInteraction, FakeMember
from usherr.cogs.admin import AdminCog
from usherr.models import DmFailed, OperationResult, TargetUser


def _bot(settings) -> SimpleNamespace:
    access = MagicMock()
    access.kick = AsyncMock(
        return_value=OperationResult(ok=True, summary="kick done", user_facing="Kicked.")
    )
    access.suspend = AsyncMock(
        return_value=OperationResult(ok=True, summary="suspend done", user_facing="Suspended.")
    )
    access.unsuspend = AsyncMock(
        return_value=OperationResult(ok=True, summary="unsuspend done", user_facing="Restored.")
    )
    access.guestpass = AsyncMock(
        return_value=OperationResult(ok=True, summary="guestpass done", user_facing="Granted.")
    )
    access.unblock = AsyncMock(
        return_value=OperationResult(ok=True, summary="unblock done", user_facing="Unblocked.")
    )
    notifier = MagicMock()
    notifier.notify_admin = AsyncMock()
    return SimpleNamespace(settings=settings, access=access, notifier=notifier)


def _target_reference(member: FakeMember) -> TargetUser:
    return TargetUser(
        discord_id=str(member.id),
        username=member.name,
        display_name=member.display_name or member.name,
        roles=tuple(r.id for r in member.roles),
        in_guild=member.in_guild,
        is_bot=member.bot,
    )


@pytest.mark.parametrize(
    ("command_name", "expected_params"),
    [
        ("kick", {"member", "reason", "confirm"}),
        ("suspend", {"member", "duration", "reason"}),
        ("unsuspend", {"member"}),
        ("guestpass", {"member", "duration", "reason"}),
        ("unblock", {"member"}),
    ],
)
def test_admin_command_decorators(command_name: str, expected_params: set[str]) -> None:
    cmd = getattr(AdminCog, command_name)
    assert isinstance(cmd, app_commands.Command)
    assert cmd.name == command_name
    assert cmd.guild_only is True
    assert cmd.default_permissions is not None
    assert cmd.default_permissions.manage_guild is True
    params = {p.name: p for p in cmd.parameters}
    assert set(params) == expected_params
    if "duration" in params:
        assert "30m" in (params["duration"].description or "")


async def test_kick_confirm_false_and_true_with_reason(make_settings) -> None:
    bot = _bot(make_settings())
    cog = AdminCog(bot)  # type: ignore[arg-type]
    member = FakeMember(id=55, name="alice", display_name="Alice")
    admin = FakeMember(id=1, name="admin")
    interaction = FakeInteraction(admin, channel_id=999)

    await AdminCog.kick.callback(cog, interaction, member)
    assert interaction.response.deferred == [{"ephemeral": True, "thinking": True}]
    bot.access.kick.assert_awaited_once_with(
        _target_reference(member), reason="", confirm=False, actor="admin"
    )
    assert interaction.followup.messages[-1] == {
        "content": "Kicked.",
        "ephemeral": True,
    }

    interaction2 = FakeInteraction(admin, channel_id=999)
    await AdminCog.kick.callback(cog, interaction2, member, reason="abuse", confirm=True)
    assert bot.access.kick.await_args.args == (_target_reference(member),)
    assert bot.access.kick.await_args.kwargs == {
        "reason": "abuse",
        "confirm": True,
        "actor": "admin",
    }


async def test_suspend_and_guestpass_parse_durations(make_settings) -> None:
    settings = make_settings(max_duration_days=3)
    bot = _bot(settings)
    cog = AdminCog(bot)  # type: ignore[arg-type]
    member = FakeMember(id=55, name="alice")
    interaction = FakeInteraction(FakeMember(id=1, name="admin"))

    await AdminCog.suspend.callback(cog, interaction, member, duration="1d12h", reason="rule break")
    bot.access.suspend.assert_awaited_once_with(
        _target_reference(member),
        timedelta(days=1, hours=12),
        reason="rule break",
        actor="admin",
    )
    assert interaction.followup.messages[-1] == {
        "content": "Suspended.",
        "ephemeral": True,
    }

    interaction2 = FakeInteraction(FakeMember(id=1, name="admin"))
    await AdminCog.guestpass.callback(cog, interaction2, member, duration="2d", reason="trial")
    bot.access.guestpass.assert_awaited_once_with(
        _target_reference(member),
        timedelta(days=2),
        reason="trial",
        actor="admin",
    )


@pytest.mark.parametrize(
    ("duration", "expected_fragment"),
    [
        ("bogus", "Invalid duration"),
        ("4d", "at most 3 days"),
        ("0m", "at least 1 minute"),
    ],
)
async def test_suspend_and_guestpass_invalid_durations(
    make_settings, duration: str, expected_fragment: str
) -> None:
    settings = make_settings(max_duration_days=3)
    bot = _bot(settings)
    cog = AdminCog(bot)  # type: ignore[arg-type]
    member = FakeMember(id=55, name="alice")

    interaction = FakeInteraction(FakeMember(id=1, name="admin"))
    await AdminCog.suspend.callback(cog, interaction, member, duration=duration)
    bot.access.suspend.assert_not_awaited()
    content = interaction.followup.messages[-1]["content"]
    assert expected_fragment in content
    assert "Examples:" in content
    assert interaction.followup.messages[-1]["ephemeral"] is True

    interaction2 = FakeInteraction(FakeMember(id=1, name="admin"))
    await AdminCog.guestpass.callback(cog, interaction2, member, duration=duration)
    bot.access.guestpass.assert_not_awaited()
    assert expected_fragment in interaction2.followup.messages[-1]["content"]


async def test_unsuspend_and_unblock_delegate(make_settings) -> None:
    bot = _bot(make_settings())
    cog = AdminCog(bot)  # type: ignore[arg-type]
    member = FakeMember(id=55, name="alice")

    interaction = FakeInteraction(FakeMember(id=1, name="admin"))
    await AdminCog.unsuspend.callback(cog, interaction, member)
    bot.access.unsuspend.assert_awaited_once_with(_target_reference(member), actor="admin")
    assert interaction.followup.messages[-1] == {
        "content": "Restored.",
        "ephemeral": True,
    }

    interaction2 = FakeInteraction(FakeMember(id=1, name="admin"))
    await AdminCog.unblock.callback(cog, interaction2, member)
    bot.access.unblock.assert_awaited_once_with(_target_reference(member), actor="admin")
    assert interaction2.followup.messages[-1] == {
        "content": "Unblocked.",
        "ephemeral": True,
    }


async def test_guestpass_dm_failed_returns_friendly_message(make_settings) -> None:
    bot = _bot(make_settings())
    bot.access.guestpass = AsyncMock(side_effect=DmFailed("DMs closed"))
    cog = AdminCog(bot)  # type: ignore[arg-type]
    interaction = FakeInteraction(FakeMember(id=1, name="admin"))
    await AdminCog.guestpass.callback(cog, interaction, FakeMember(id=5, name="bob"), duration="1h")
    assert interaction.followup.messages == [
        {
            "content": ("Couldn't DM the member — ask them to enable DMs and re-run `/guestpass`."),
            "ephemeral": True,
        }
    ]
    bot.notifier.notify_admin.assert_not_awaited()


@pytest.mark.parametrize(
    ("command_name", "attr", "extra_args"),
    [
        ("kick", "kick", ()),
        ("suspend", "suspend", ("1h",)),
        ("guestpass", "guestpass", ("1h",)),
    ],
)
async def test_unexpected_exception_notifies_admin_and_replies(
    make_settings, command_name: str, attr: str, extra_args: tuple[str, ...]
) -> None:
    bot = _bot(make_settings())
    getattr(bot.access, attr).side_effect = RuntimeError("boom")
    cog = AdminCog(bot)  # type: ignore[arg-type]
    member = FakeMember(id=55, name="alice")
    interaction = FakeInteraction(FakeMember(id=1, name="admin"))

    callback = getattr(AdminCog, command_name).callback
    await callback(cog, interaction, member, *extra_args)

    assert interaction.response.deferred == [{"ephemeral": True, "thinking": True}]
    bot.notifier.notify_admin.assert_awaited_once()
    notice = bot.notifier.notify_admin.await_args.args[0]
    assert f"`/{command_name}` failed" in notice
    assert "boom" in notice
    assert interaction.followup.messages[-1]["ephemeral"] is True
    assert f"/{command_name}" in interaction.followup.messages[-1]["content"]
    assert "Something went wrong" in interaction.followup.messages[-1]["content"]
