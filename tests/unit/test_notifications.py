from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import discord

from tests.unit.test_onboarding import (
    PREFIX_A,
    PREFIX_B,
    SYNTH_A,
    SYNTH_B,
    install_synthetic_locale,
    synthetic_bot,
)
from usherr.models import RelayFile
from usherr.notifications import DiscordNotifier


def _http_error(cls, status: int = 403) -> Exception:
    response = MagicMock(status=status, reason="Forbidden")
    return cls(response, "test error")


def _make_bot(settings):
    bot = MagicMock()
    bot.settings = settings
    bot.get_user = MagicMock(return_value=None)
    bot.fetch_user = AsyncMock()
    bot.get_channel = MagicMock(return_value=None)
    bot.fetch_channel = AsyncMock()
    bot.get_guild = MagicMock(return_value=None)
    bot.guilds = []
    return bot


async def test_discord_notifier_methods_exist(make_settings) -> None:
    settings = make_settings()
    notifier = DiscordNotifier(_make_bot(settings))
    assert notifier.settings is settings
    for method in (
        "send_dm",
        "notify_admin",
        "hide_invite_channel",
        "swap_onboarding_roles",
        "grant_default_role",
        "kick_member",
    ):
        assert callable(getattr(notifier, method))


async def test_send_dm_success_truncates_text_and_limits_files(make_settings) -> None:
    settings = make_settings()
    bot = _make_bot(settings)
    user = MagicMock()
    user.send = AsyncMock()
    bot.get_user.return_value = user
    notifier = DiscordNotifier(bot)

    files = [RelayFile(filename=f"file{i}.conf", content=f"content-{i}".encode()) for i in range(6)]
    result = await notifier.send_dm("123", "x" * 2500, files=files)

    assert result is True
    bot.get_user.assert_called_once_with(123)
    user.send.assert_awaited_once()
    args, kwargs = user.send.await_args
    assert len(args[0]) == 1900
    assert "files" in kwargs
    sent_files = kwargs["files"]
    assert len(sent_files) == 5
    assert all(isinstance(f, discord.File) for f in sent_files)
    assert [f.filename for f in sent_files] == [f"file{i}.conf" for i in range(5)]


async def test_send_dm_without_files_and_with_fetch_user(make_settings) -> None:
    settings = make_settings()
    bot = _make_bot(settings)
    user = MagicMock()
    user.send = AsyncMock()
    bot.fetch_user.return_value = user
    notifier = DiscordNotifier(bot)

    assert await notifier.send_dm("456", "hello") is True
    bot.fetch_user.assert_awaited_once_with(456)
    args, kwargs = user.send.await_args
    assert args == ("hello",)
    assert kwargs == {}


async def test_send_dm_failure_paths(make_settings) -> None:
    settings = make_settings()
    bot = _make_bot(settings)
    notifier = DiscordNotifier(bot)

    assert await notifier.send_dm("not-an-id", "hi") is False
    assert bot.get_user.call_count == 0

    bot.fetch_user.side_effect = _http_error(discord.NotFound, 404)
    assert await notifier.send_dm("123", "hi") is False

    bot.fetch_user.side_effect = _http_error(discord.HTTPException, 500)
    assert await notifier.send_dm("123", "hi") is False

    bot.fetch_user.side_effect = None
    bot.fetch_user.return_value = None
    assert await notifier.send_dm("123", "hi") is False

    user = MagicMock()
    user.send = AsyncMock(side_effect=_http_error(discord.Forbidden, 403))
    bot.get_user.return_value = user
    assert await notifier.send_dm("123", "hi") is False

    user.send = AsyncMock(side_effect=_http_error(discord.HTTPException, 500))
    assert await notifier.send_dm("123", "hi") is False


async def test_notify_admin_no_channel_configured(make_settings) -> None:
    settings = make_settings(admin_channel_id=None)
    bot = _make_bot(settings)
    notifier = DiscordNotifier(bot)
    await notifier.notify_admin("hello")
    assert bot.get_channel.call_count == 0


async def test_notify_admin_sends_truncated_message_and_fetches_channel(make_settings) -> None:
    settings = make_settings(admin_channel_id=555)
    bot = _make_bot(settings)
    channel = MagicMock()
    channel.send = AsyncMock()
    bot.get_channel.return_value = channel
    notifier = DiscordNotifier(bot)

    await notifier.notify_admin("m" * 2500)
    bot.get_channel.assert_called_once_with(555)
    channel.send.assert_awaited_once()
    assert len(channel.send.await_args.args[0]) == 1900

    bot.get_channel.reset_mock()
    bot.get_channel.return_value = None
    bot.fetch_channel.return_value = channel
    channel.send.reset_mock()
    await notifier.notify_admin("fetched")
    bot.get_channel.assert_called_once_with(555)
    bot.fetch_channel.assert_awaited_once_with(555)
    channel.send.assert_awaited_once_with("fetched")


async def test_notify_admin_swallows_errors(make_settings) -> None:
    settings = make_settings(admin_channel_id=555)
    bot = _make_bot(settings)
    bot.get_channel.return_value = None
    bot.fetch_channel.side_effect = RuntimeError("channel fetch failed")
    notifier = DiscordNotifier(bot)
    await notifier.notify_admin("hello")

    channel = MagicMock()
    channel.send = AsyncMock(side_effect=RuntimeError("send failed"))
    bot.fetch_channel.side_effect = None
    bot.fetch_channel.return_value = channel
    await notifier.notify_admin("hello")


def _hide_channel_fixture(make_settings, monkeypatch):
    settings = make_settings(
        invites_channel_id=222,
        hide_invite_channel=True,
        legacy_hide_channels=(222,),
    )
    bot = _make_bot(settings)
    guild = MagicMock()
    member = MagicMock()
    member.id = 123
    guild.get_member = MagicMock(return_value=member)
    guild.fetch_member = AsyncMock(return_value=member)
    channel = MagicMock(spec=discord.TextChannel)
    channel.guild = guild
    channel.name = "invites"
    overwrite = MagicMock()
    channel.overwrites_for = MagicMock(return_value=overwrite)
    channel.set_permissions = AsyncMock()
    bot.get_channel.return_value = channel
    notifier = DiscordNotifier(bot)
    notify_admin = AsyncMock()
    monkeypatch.setattr(notifier, "notify_admin", notify_admin)
    return notifier, bot, channel, guild, member, overwrite, notify_admin


async def test_hide_invite_channel_success(make_settings, monkeypatch) -> None:
    notifier, bot, channel, guild, member, overwrite, _ = _hide_channel_fixture(
        make_settings, monkeypatch
    )
    assert await notifier.hide_invite_channel("123") is True
    bot.get_channel.assert_called_once_with(222)
    channel.overwrites_for.assert_called_once_with(member)
    overwrite.update.assert_called_once_with(view_channel=False)
    channel.set_permissions.assert_awaited_once_with(
        member, overwrite=overwrite, reason="invite completed"
    )


async def test_hide_invite_channel_disabled_or_unconfigured(make_settings, monkeypatch) -> None:
    notifier, bot, *_ = _hide_channel_fixture(make_settings, monkeypatch)
    notifier.bot.settings = make_settings(
        hide_invite_channel=False, invites_channel_id=222, legacy_hide_channels=(222,)
    )
    assert await notifier.hide_invite_channel("123") is False
    assert bot.get_channel.call_count == 0

    notifier.bot.settings = make_settings(
        hide_invite_channel=True, invites_channel_id=None, legacy_hide_channels=(222,)
    )
    assert await notifier.hide_invite_channel("123") is False
    assert bot.get_channel.call_count == 0

    notifier.bot.settings = make_settings(
        hide_invite_channel=True, invites_channel_id=222, legacy_hide_channels=()
    )
    assert await notifier.hide_invite_channel("123") is False
    assert bot.get_channel.call_count == 0

    notifier.bot.settings = make_settings(
        hide_invite_channel=True, invites_channel_id=222, legacy_hide_channels=(222,)
    )
    assert await notifier.hide_invite_channel("bad-id") is False


async def test_hide_invite_channel_fetch_channel_and_not_text_channel(
    make_settings, monkeypatch
) -> None:
    notifier, bot, channel, guild, member, overwrite, _ = _hide_channel_fixture(
        make_settings, monkeypatch
    )
    bot.get_channel.return_value = None
    bot.fetch_channel.return_value = channel
    assert await notifier.hide_invite_channel("123") is True
    bot.fetch_channel.assert_awaited_once_with(222)

    bot.fetch_channel.side_effect = _http_error(discord.HTTPException, 500)
    assert await notifier.hide_invite_channel("123") is False

    bot.fetch_channel.side_effect = None
    bot.get_channel.return_value = MagicMock()  # not a TextChannel
    assert await notifier.hide_invite_channel("123") is False


async def test_hide_invite_channel_member_resolution_paths(make_settings, monkeypatch) -> None:
    notifier, bot, channel, guild, member, overwrite, _ = _hide_channel_fixture(
        make_settings, monkeypatch
    )
    guild.get_member.return_value = None
    assert await notifier.hide_invite_channel("123") is True
    guild.fetch_member.assert_awaited_once_with(123)

    guild.fetch_member.side_effect = _http_error(discord.NotFound, 404)
    assert await notifier.hide_invite_channel("123") is False

    guild.fetch_member.side_effect = _http_error(discord.HTTPException, 500)
    assert await notifier.hide_invite_channel("123") is False

    guild.fetch_member.side_effect = None
    guild.fetch_member.return_value = None
    assert await notifier.hide_invite_channel("123") is False


async def test_hide_invite_channel_forbidden_notifies_admin(make_settings, monkeypatch) -> None:
    notifier, bot, channel, guild, member, overwrite, notify_admin = _hide_channel_fixture(
        make_settings, monkeypatch
    )
    channel.set_permissions = AsyncMock(side_effect=_http_error(discord.Forbidden, 403))
    assert await notifier.hide_invite_channel("123") is False
    notify_admin.assert_awaited_once()
    message = notify_admin.await_args.args[0]
    assert "Could not hide" in message
    assert "<#222>" in message
    assert "<@123>" in message

    notify_admin.reset_mock()
    channel.set_permissions = AsyncMock(side_effect=_http_error(discord.HTTPException, 500))
    assert await notifier.hide_invite_channel("123") is False
    notify_admin.assert_not_awaited()


def _swap_fixture(make_settings, monkeypatch):
    settings = make_settings(guild_id=111, onboarding_role_id=333, member_role_id=444)
    bot = _make_bot(settings)
    guild = MagicMock()
    guild.id = 111
    member = MagicMock()
    member.id = 555
    old_role = MagicMock()
    old_role.id = 333
    new_role = MagicMock()
    new_role.id = 444
    member.roles = [old_role]
    member.remove_roles = AsyncMock()
    member.add_roles = AsyncMock()
    guild.get_member = MagicMock(return_value=member)
    guild.fetch_member = AsyncMock(return_value=member)
    roles = {333: old_role, 444: new_role}
    guild.get_role = MagicMock(side_effect=lambda role_id: roles.get(role_id))
    guild.fetch_roles = AsyncMock(return_value=[old_role, new_role])
    bot.get_guild.return_value = guild
    notifier = DiscordNotifier(bot)
    notify_admin = AsyncMock()
    monkeypatch.setattr(notifier, "notify_admin", notify_admin)
    return notifier, bot, guild, member, old_role, new_role, notify_admin


async def test_swap_onboarding_roles_success(make_settings, monkeypatch) -> None:
    notifier, bot, guild, member, old_role, new_role, notify_admin = _swap_fixture(
        make_settings, monkeypatch
    )
    assert await notifier.swap_onboarding_roles("555") is True
    bot.get_guild.assert_called_once_with(111)
    member.remove_roles.assert_awaited_once_with(
        old_role, reason="onboarding complete; switching to member role"
    )
    member.add_roles.assert_awaited_once_with(
        new_role, reason="onboarding complete; switched to member role"
    )
    notify_admin.assert_not_awaited()

    # Already swapped: nothing to change.
    member.remove_roles.reset_mock()
    member.add_roles.reset_mock()
    member.roles = [new_role]
    assert await notifier.swap_onboarding_roles("555") is False
    member.remove_roles.assert_not_awaited()
    member.add_roles.assert_not_awaited()


async def test_swap_onboarding_roles_no_roles_configured(make_settings) -> None:
    notifier, bot, *_ = _swap_fixture(make_settings, MagicMock())
    notifier.bot.settings = make_settings(onboarding_role_id=None, member_role_id=None)
    assert await notifier.swap_onboarding_roles("not-an-id") is True
    assert bot.get_guild.call_count == 0

    notifier.bot.settings = make_settings(onboarding_role_id=333, member_role_id=None)
    assert await notifier.swap_onboarding_roles("bad-id") is False


async def test_swap_onboarding_roles_member_lookup_paths(make_settings, monkeypatch) -> None:
    notifier, bot, guild, member, old_role, new_role, notify_admin = _swap_fixture(
        make_settings, monkeypatch
    )
    guild.get_member.return_value = None
    assert await notifier.swap_onboarding_roles("555") is True
    guild.fetch_member.assert_awaited_once_with(555)

    guild.fetch_member.side_effect = _http_error(discord.NotFound, 404)
    assert await notifier.swap_onboarding_roles("555") is False

    guild.fetch_member.side_effect = _http_error(discord.HTTPException, 500)
    assert await notifier.swap_onboarding_roles("555") is False
    notify_admin.assert_awaited_once()
    notify_admin.reset_mock()

    guild.fetch_member.side_effect = None
    guild.fetch_member.return_value = None
    assert await notifier.swap_onboarding_roles("555") is False

    # Guild fallback and missing guild.
    guild.get_member.return_value = member
    guild.fetch_member.return_value = member
    bot.get_guild.return_value = None
    bot.guilds = [guild]
    assert await notifier.swap_onboarding_roles("555") is True
    bot.guilds = []
    assert await notifier.swap_onboarding_roles("555") is False


async def test_swap_onboarding_roles_missing_member_role(make_settings, monkeypatch) -> None:
    notifier, bot, guild, member, old_role, new_role, notify_admin = _swap_fixture(
        make_settings, monkeypatch
    )
    guild.get_role.side_effect = None
    guild.get_role.return_value = None
    guild.fetch_roles.return_value = []
    assert await notifier.swap_onboarding_roles("555") is False
    guild.fetch_roles.assert_awaited_once()
    notify_admin.assert_awaited_once()
    assert "does not exist" in notify_admin.await_args.args[0]

    notify_admin.reset_mock()
    guild.fetch_roles.side_effect = _http_error(discord.HTTPException, 500)
    assert await notifier.swap_onboarding_roles("555") is False
    notify_admin.assert_awaited_once()
    guild.fetch_roles.side_effect = None

    # Role found via fetch_roles works.
    notify_admin.reset_mock()
    member.roles = []
    guild.fetch_roles.return_value = [old_role, new_role]
    assert await notifier.swap_onboarding_roles("555") is True
    notify_admin.assert_not_awaited()


async def test_swap_onboarding_roles_requires_member_role(
    make_settings, monkeypatch, caplog
) -> None:
    notifier, bot, guild, member, old_role, new_role, notify_admin = _swap_fixture(
        make_settings, monkeypatch
    )
    notifier.bot.settings = make_settings(guild_id=111, onboarding_role_id=333, member_role_id=None)
    with caplog.at_level("WARNING", logger="usherr.notifications"):
        assert await notifier.swap_onboarding_roles("555") is False
    member.remove_roles.assert_not_awaited()
    member.add_roles.assert_not_awaited()
    notify_admin.assert_not_awaited()
    assert "member_role_id" in caplog.text


async def test_swap_onboarding_roles_missing_member_role_keeps_onboarding_role(
    make_settings, monkeypatch
) -> None:
    notifier, bot, guild, member, old_role, new_role, notify_admin = _swap_fixture(
        make_settings, monkeypatch
    )
    guild.get_role.side_effect = None
    guild.get_role.return_value = None
    guild.fetch_roles.return_value = []
    assert await notifier.swap_onboarding_roles("555") is False
    member.remove_roles.assert_not_awaited()
    member.add_roles.assert_not_awaited()


async def test_swap_onboarding_roles_forbidden_and_http_errors(make_settings, monkeypatch) -> None:
    notifier, bot, guild, member, old_role, new_role, notify_admin = _swap_fixture(
        make_settings, monkeypatch
    )
    member.remove_roles = AsyncMock(side_effect=_http_error(discord.Forbidden, 403))
    assert await notifier.swap_onboarding_roles("555") is False
    notify_admin.assert_awaited_once()
    message = notify_admin.await_args.args[0]
    assert "Could not swap onboarding roles" in message
    assert "<@555>" in message

    notify_admin.reset_mock()
    member.remove_roles = AsyncMock(side_effect=_http_error(discord.NotFound, 404))
    assert await notifier.swap_onboarding_roles("555") is False
    notify_admin.assert_not_awaited()

    notify_admin.reset_mock()
    member.remove_roles = AsyncMock(side_effect=_http_error(discord.HTTPException, 500))
    assert await notifier.swap_onboarding_roles("555") is False
    notify_admin.assert_awaited_once()

    notify_admin.reset_mock()
    member.remove_roles = AsyncMock()
    member.add_roles = AsyncMock(side_effect=_http_error(discord.Forbidden, 403))
    assert await notifier.swap_onboarding_roles("555") is False
    notify_admin.assert_awaited_once()


def _grant_fixture(make_settings, monkeypatch):
    settings = make_settings(guild_id=111, user_default_discord_role_id=333)
    bot = _make_bot(settings)
    guild = MagicMock()
    guild.id = 111
    member = MagicMock()
    member.id = 555
    member.roles = []
    member.add_roles = AsyncMock()
    role = MagicMock()
    role.id = 333
    role.name = "Viewer"
    guild.get_member = MagicMock(return_value=member)
    guild.fetch_member = AsyncMock(return_value=member)
    guild.get_role = MagicMock(return_value=role)
    guild.fetch_roles = AsyncMock(return_value=[role])
    bot.get_guild.return_value = guild
    notifier = DiscordNotifier(bot)
    notify_admin = AsyncMock()
    monkeypatch.setattr(notifier, "notify_admin", notify_admin)
    return notifier, bot, guild, member, role, notify_admin


async def test_grant_default_role_success_and_already_has_role(make_settings, monkeypatch) -> None:
    notifier, bot, guild, member, role, notify_admin = _grant_fixture(make_settings, monkeypatch)
    assert await notifier.grant_default_role("555") is True
    bot.get_guild.assert_called_once_with(111)
    guild.get_role.assert_called_once_with(333)
    member.add_roles.assert_awaited_once_with(role, reason="default role for new member")
    notify_admin.assert_not_awaited()

    member.add_roles.reset_mock()
    member.roles = [role]
    assert await notifier.grant_default_role("555") is True
    member.add_roles.assert_not_awaited()


async def test_grant_default_role_unconfigured_and_guild_fallback(
    make_settings, monkeypatch
) -> None:
    notifier, bot, guild, member, role, _ = _grant_fixture(make_settings, monkeypatch)
    notifier.bot.settings = make_settings(user_default_discord_role_id=None)
    assert await notifier.grant_default_role("555") is False
    assert bot.get_guild.call_count == 0

    notifier.bot.settings = make_settings(guild_id=111, user_default_discord_role_id=333)
    bot.get_guild.return_value = None
    bot.guilds = [guild]
    assert await notifier.grant_default_role("555") is True

    bot.guilds = []
    assert await notifier.grant_default_role("555") is False
    assert await notifier.grant_default_role("bad-id") is False


async def test_grant_default_role_member_and_role_lookup_paths(make_settings, monkeypatch) -> None:
    notifier, bot, guild, member, role, notify_admin = _grant_fixture(make_settings, monkeypatch)
    guild.get_member.return_value = None
    assert await notifier.grant_default_role("555") is True
    guild.fetch_member.assert_awaited_once_with(555)

    guild.fetch_member.side_effect = _http_error(discord.NotFound, 404)
    assert await notifier.grant_default_role("555") is False
    guild.fetch_member.side_effect = _http_error(discord.HTTPException, 500)
    assert await notifier.grant_default_role("555") is False

    guild.fetch_member.side_effect = None
    guild.fetch_member.return_value = None
    assert await notifier.grant_default_role("555") is False

    guild.get_member.return_value = member
    guild.fetch_member.return_value = member
    member.add_roles.reset_mock()
    guild.get_role.return_value = None
    guild.fetch_roles.return_value = [role]
    assert await notifier.grant_default_role("555") is True
    guild.fetch_roles.assert_awaited_once()

    guild.fetch_roles.reset_mock()
    guild.fetch_roles.side_effect = _http_error(discord.HTTPException, 500)
    assert await notifier.grant_default_role("555") is False
    guild.fetch_roles.side_effect = None

    guild.fetch_roles.return_value = []
    notify_admin.reset_mock()
    assert await notifier.grant_default_role("555") is False
    notify_admin.assert_awaited_once()
    assert "USER_DEFAULT_DISCORD_ROLE_ID" in notify_admin.await_args.args[0]


async def test_grant_default_role_forbidden_and_http_errors(make_settings, monkeypatch) -> None:
    notifier, bot, guild, member, role, notify_admin = _grant_fixture(make_settings, monkeypatch)
    member.add_roles = AsyncMock(side_effect=_http_error(discord.Forbidden, 403))
    assert await notifier.grant_default_role("555") is False
    notify_admin.assert_awaited_once()
    message = notify_admin.await_args.args[0]
    assert "Viewer" in message
    assert "<@555>" in message

    notify_admin.reset_mock()
    member.add_roles = AsyncMock(side_effect=_http_error(discord.HTTPException, 500))
    assert await notifier.grant_default_role("555") is False
    notify_admin.assert_not_awaited()


def _kick_fixture(make_settings):
    settings = make_settings(guild_id=111)
    bot = _make_bot(settings)
    guild = MagicMock()
    guild.id = 111
    member = MagicMock()
    member.id = 555
    guild.get_member = MagicMock(return_value=member)
    guild.fetch_member = AsyncMock(return_value=member)
    guild.kick = AsyncMock()
    bot.get_guild.return_value = guild
    notifier = DiscordNotifier(bot)
    return notifier, bot, guild, member


async def test_kick_member_success_and_fetch_member(make_settings) -> None:
    notifier, bot, guild, member = _kick_fixture(make_settings)
    assert await notifier.kick_member("555") is True
    guild.kick.assert_awaited_once_with(member, reason="kicked by admin")

    guild.get_member.return_value = None
    guild.kick.reset_mock()
    assert await notifier.kick_member("555") is True
    guild.fetch_member.assert_awaited_once_with(555)
    guild.kick.assert_awaited_once_with(member, reason="kicked by admin")


async def test_kick_member_not_found_and_errors(make_settings) -> None:
    notifier, bot, guild, member = _kick_fixture(make_settings)
    guild.get_member.return_value = None
    guild.fetch_member.side_effect = _http_error(discord.NotFound, 404)
    assert await notifier.kick_member("555") is True
    guild.kick.assert_not_awaited()

    guild.fetch_member.side_effect = _http_error(discord.HTTPException, 500)
    assert await notifier.kick_member("555") is False
    guild.fetch_member.side_effect = None
    guild.fetch_member.return_value = None
    assert await notifier.kick_member("555") is True

    guild.get_member.return_value = member
    guild.kick = AsyncMock(side_effect=_http_error(discord.NotFound, 404))
    assert await notifier.kick_member("555") is True
    guild.kick = AsyncMock(side_effect=_http_error(discord.Forbidden, 403))
    assert await notifier.kick_member("555") is False
    guild.kick = AsyncMock(side_effect=_http_error(discord.HTTPException, 500))
    assert await notifier.kick_member("555") is False


async def test_kick_member_guild_fallback_and_invalid(make_settings) -> None:
    notifier, bot, guild, member = _kick_fixture(make_settings)
    bot.get_guild.return_value = None
    bot.guilds = [guild]
    assert await notifier.kick_member("555") is True

    bot.guilds = []
    assert await notifier.kick_member("555") is False
    assert await notifier.kick_member("bad-id") is False


async def test_notifier_admin_warnings_use_discord_locale(make_settings, monkeypatch) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(
        discord_locale=SYNTH_B,
        default_locale=SYNTH_A,
        invites_channel_id=222,
        hide_invite_channel=True,
        legacy_hide_channels=(222,),
    )
    notifier, bot, channel, guild, member, overwrite, notify_admin = _hide_channel_fixture(
        make_settings, monkeypatch
    )
    bot.settings = settings
    channel.set_permissions = AsyncMock(side_effect=_http_error(discord.Forbidden, 403))
    assert await notifier.hide_invite_channel("123") is False
    notify_admin.assert_awaited_once()
    assert notify_admin.await_args.args[0] == f"[{PREFIX_B}] admin hide failed 222 123"

    # Unsupported discord.locale falls back to English, never webui.default_locale.
    notify_admin.reset_mock()
    bot.settings = make_settings(
        discord_locale="fr-FR",
        default_locale=SYNTH_A,
        invites_channel_id=222,
        hide_invite_channel=True,
        legacy_hide_channels=(222,),
    )
    assert await notifier.hide_invite_channel("123") is False
    message = notify_admin.await_args.args[0]
    assert "Could not hide" in message
    assert f"[{PREFIX_A}]" not in message


async def test_notifier_role_swap_warning_uses_discord_locale(make_settings, monkeypatch) -> None:
    install_synthetic_locale(monkeypatch, SYNTH_A, synthetic_bot(PREFIX_A))
    install_synthetic_locale(monkeypatch, SYNTH_B, synthetic_bot(PREFIX_B))
    settings = make_settings(
        guild_id=111,
        onboarding_role_id=333,
        member_role_id=444,
        discord_locale=SYNTH_B,
        default_locale=SYNTH_A,
    )
    notifier, bot, guild, member, old_role, new_role, notify_admin = _swap_fixture(
        make_settings, monkeypatch
    )
    bot.settings = settings
    member.remove_roles = AsyncMock(side_effect=_http_error(discord.Forbidden, 403))
    assert await notifier.swap_onboarding_roles("555") is False
    notify_admin.assert_awaited_once()
    assert notify_admin.await_args.args[0] == f"[{PREFIX_B}] admin swap forbidden <@555>"
