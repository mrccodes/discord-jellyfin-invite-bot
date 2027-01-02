from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from tests.conftest import FakeInteraction, FakeMember
from usherr import i18n
from usherr.cogs.admin import AdminCog
from usherr.models import DmFailed, OperationResult, StepResult, TargetUser

EXPECTED_ADMIN_COMMAND_STRINGS = {
    "commands.kick.description": "Kick a member and remove their media accounts (admin only)",
    "commands.kick.params.member": "Discord member to kick",
    "commands.kick.params.reason": "Optional reason recorded in the audit log",
    "commands.kick.params.confirm": "Set true to actually execute (preview otherwise)",
    "commands.suspend.description": (
        "Suspend a member's Jellyfin access for a duration (admin only)"
    ),
    "commands.suspend.params.member": "Discord member to suspend",
    "commands.suspend.params.reason": "Optional reason recorded in the audit log",
    "commands.unsuspend.description": "End a member's active Jellyfin suspension (admin only)",
    "commands.unsuspend.params.member": "Discord member to unsuspend",
    "commands.guestpass.description": (
        "Grant a member a temporary guest pass for a duration (admin only)"
    ),
    "commands.guestpass.params.member": "Discord member to grant guest access",
    "commands.guestpass.params.reason": "Optional reason recorded in the audit log",
    "commands.unblock.description": "Remove a member from the blocklist (admin only)",
    "commands.unblock.params.member": "Discord member to unblock",
    "commands.shared.duration": "e.g. 30m, 12h, 7d, 2w, 1d12h",
}


def _command_catalog() -> dict[str, str]:
    raw = json.loads((i18n.LOCALES_DIR / "en" / "commands.json").read_text(encoding="utf-8"))
    flat: dict[str, str] = {}

    def walk(node: dict[str, object], prefix: str) -> None:
        for key, value in node.items():
            path = f"{prefix}.{key}"
            if isinstance(value, dict):
                walk(value, path)
            else:
                flat[path] = str(value)

    walk(raw, "commands")
    return flat


def _install_synthetic_catalogs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        i18n,
        "_CATALOGS",
        {
            "en": {
                "cogs": {
                    "admin": {
                        "dm_failed": (
                            "Couldn't DM the member — ask them to enable DMs and re-run "
                            "`/{{command}}`."
                        ),
                        "unexpected": (
                            "Something went wrong with `/{{command}}` — an admin has been notified."
                        ),
                    },
                    "notification": {
                        "command_failed": "⚠️ `/{{command}}` failed: {{error}}",
                    },
                },
                "bot": {
                    "report": {
                        "status": {"failed": "failed", "ok": "ok", "skipped": "skipped"},
                        "step": "- {{name}}: {{status}}",
                        "step_detail": "- {{name}}: {{status}} ({{detail}})",
                    }
                },
            },
            "de-DE": {
                "cogs": {
                    "admin": {
                        "dm_failed": "SYNTH-DM `/{{command}}`",
                        "unexpected": "SYNTH-ERR `/{{command}}`",
                    },
                    "notification": {
                        "command_failed": "SYNTH-NOTICE `/{{command}}`: {{error}}",
                    },
                },
                "bot": {
                    "report": {
                        "status": {
                            "failed": "SYNTH-failed",
                            "ok": "SYNTH-ok",
                            "skipped": "SYNTH-skipped",
                        },
                        "step": "SYNTH {{name}}: {{status}}",
                        "step_detail": "SYNTH {{name}}: {{status}} ({{detail}})",
                    }
                },
            },
        },
    )
    monkeypatch.setattr(i18n, "_DISCORD_MAP", {"de-DE": "de"})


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


def test_english_admin_command_catalog_preserves_wording() -> None:
    catalog = _command_catalog()
    for key, expected in EXPECTED_ADMIN_COMMAND_STRINGS.items():
        assert catalog[key] == expected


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
    catalog = _command_catalog()
    assert isinstance(cmd._locale_description, app_commands.locale_str)
    assert cmd._locale_description.message == f"commands.{command_name}.description"
    assert cmd.description == f"commands.{command_name}.description"
    assert catalog[cmd._locale_description.message]
    params = {p.name: p for p in cmd.parameters}
    assert set(params) == expected_params
    for name, param in params.items():
        locale_description = param.locale_description
        assert isinstance(locale_description, app_commands.locale_str)
        key = locale_description.message
        if name == "duration":
            assert key == "commands.shared.duration"
        else:
            assert key == f"commands.{command_name}.params.{name}"
        assert catalog[key]
    if "duration" in params:
        duration_key = params["duration"].locale_description.message
        assert "30m" in catalog[duration_key]


async def test_kick_confirm_false_and_true_with_reason(make_settings) -> None:
    bot = _bot(make_settings())
    cog = AdminCog(bot)  # type: ignore[arg-type]
    member = FakeMember(id=55, name="alice", display_name="Alice")
    admin = FakeMember(id=1, name="admin")
    interaction = FakeInteraction(admin, channel_id=999)

    await AdminCog.kick.callback(cog, interaction, member)
    assert interaction.response.deferred == [{"ephemeral": True, "thinking": True}]
    bot.access.kick.assert_awaited_once_with(
        _target_reference(member), reason="", confirm=False, actor="admin", locale="en"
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
        "locale": "en",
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
        locale="en",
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
        locale="en",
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
    bot.access.unsuspend.assert_awaited_once_with(
        _target_reference(member), actor="admin", locale="en"
    )
    assert interaction.followup.messages[-1] == {
        "content": "Restored.",
        "ephemeral": True,
    }

    interaction2 = FakeInteraction(FakeMember(id=1, name="admin"))
    await AdminCog.unblock.callback(cog, interaction2, member)
    bot.access.unblock.assert_awaited_once_with(
        _target_reference(member), actor="admin", locale="en"
    )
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


async def test_command_uses_interaction_locale_and_records_acting_user(
    make_settings, monkeypatch
) -> None:
    _install_synthetic_catalogs(monkeypatch)
    settings = make_settings()
    bot = _bot(settings)
    bot.repo = MagicMock()
    bot.repo.set_user_locale = AsyncMock()
    bot.access.suspend = AsyncMock(
        return_value=OperationResult(
            ok=False,
            summary="Summary",
            steps=(StepResult("blocklist", False),),
        )
    )
    cog = AdminCog(bot)  # type: ignore[arg-type]
    member = FakeMember(id=55, name="alice")
    interaction = FakeInteraction(FakeMember(id=1, name="admin"))
    interaction.locale = discord.Locale.german

    await AdminCog.suspend.callback(cog, interaction, member, duration="1h")

    assert bot.access.suspend.await_args.kwargs["locale"] == "de-DE"
    assert interaction.followup.messages[-1] == {
        "content": "Summary\nSYNTH blocklist: SYNTH-failed",
        "ephemeral": True,
    }
    bot.repo.set_user_locale.assert_awaited_once_with("1", "de-DE")


async def test_guestpass_dm_failed_uses_interaction_locale(make_settings, monkeypatch) -> None:
    _install_synthetic_catalogs(monkeypatch)
    settings = make_settings()
    bot = _bot(settings)
    bot.access.guestpass = AsyncMock(side_effect=DmFailed("DMs closed"))
    cog = AdminCog(bot)  # type: ignore[arg-type]
    interaction = FakeInteraction(FakeMember(id=1, name="admin"))
    interaction.locale = discord.Locale.german

    await AdminCog.guestpass.callback(cog, interaction, FakeMember(id=5, name="bob"), duration="1h")

    assert interaction.followup.messages == [
        {"content": "SYNTH-DM `/guestpass`", "ephemeral": True}
    ]


async def test_unexpected_notice_uses_discord_locale_catalog(make_settings, monkeypatch) -> None:
    _install_synthetic_catalogs(monkeypatch)
    settings = make_settings(discord_locale="de-DE")
    bot = _bot(settings)
    bot.access.kick = AsyncMock(side_effect=RuntimeError("boom"))
    cog = AdminCog(bot)  # type: ignore[arg-type]
    interaction = FakeInteraction(FakeMember(id=1, name="admin"))

    await AdminCog.kick.callback(cog, interaction, FakeMember(id=55, name="alice"))

    assert bot.notifier.notify_admin.await_args.args[0] == "SYNTH-NOTICE `/kick`: boom"
    assert interaction.followup.messages[-1]["content"] == "SYNTH-ERR `/kick`"
