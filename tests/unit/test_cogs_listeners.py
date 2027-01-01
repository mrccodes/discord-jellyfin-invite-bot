from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from tests.conftest import FakeMember
from usherr.cogs.listeners import ListenersCog
from usherr.models import TargetUser


def _bot(settings) -> SimpleNamespace:
    onboarding = MagicMock()
    onboarding.backfill_hidden_channels = AsyncMock()
    onboarding.backfill_role_swaps = AsyncMock()
    membership = MagicMock()
    membership.on_member_join = AsyncMock()
    membership.on_member_leave = AsyncMock()
    membership.on_member_role_lost = AsyncMock()
    return SimpleNamespace(settings=settings, onboarding=onboarding, membership=membership)


def test_listener_markers() -> None:
    for name in ("on_ready", "on_member_join", "on_member_remove", "on_member_update"):
        method = getattr(ListenersCog, name)
        assert method.__cog_listener__ is True
        assert name in method.__cog_listener_names__


async def test_on_ready_backfills_once_and_swallows_errors(make_settings) -> None:
    bot = _bot(make_settings())
    cog = ListenersCog(bot)  # type: ignore[arg-type]
    await cog.on_ready()
    await cog.on_ready()
    bot.onboarding.backfill_hidden_channels.assert_awaited_once_with()
    bot.onboarding.backfill_role_swaps.assert_awaited_once_with()

    bot2 = _bot(make_settings())
    bot2.onboarding.backfill_hidden_channels = AsyncMock(
        side_effect=RuntimeError("backfill failed")
    )
    cog2 = ListenersCog(bot2)  # type: ignore[arg-type]
    await cog2.on_ready()
    await cog2.on_ready()
    assert cog2._backfilled is True
    bot2.onboarding.backfill_hidden_channels.assert_awaited_once()
    bot2.onboarding.backfill_role_swaps.assert_awaited_once()

    bot3 = _bot(make_settings())
    bot3.onboarding.backfill_role_swaps = AsyncMock(
        side_effect=RuntimeError("role backfill failed")
    )
    cog3 = ListenersCog(bot3)  # type: ignore[arg-type]
    await cog3.on_ready()
    bot3.onboarding.backfill_hidden_channels.assert_awaited_once()

    # Missing onboarding service is a no-op.
    bot4 = _bot(make_settings())
    bot4.onboarding = None
    cog4 = ListenersCog(bot4)  # type: ignore[arg-type]
    await cog4.on_ready()
    assert cog4._backfilled is True


async def test_on_member_join_filters_and_calls_membership(make_settings) -> None:
    settings = make_settings(guild_id=111)
    bot = _bot(settings)
    cog = ListenersCog(bot)  # type: ignore[arg-type]

    await cog.on_member_join(FakeMember(id=1, guild_id=999))
    await cog.on_member_join(FakeMember(id=2, bot=True, guild_id=111))
    bot.membership.on_member_join.assert_not_awaited()

    member = FakeMember(
        id=3,
        name="bob",
        display_name="Bob",
        roles=(5, 6),
        guild_id=111,
    )
    await cog.on_member_join(member)
    bot.membership.on_member_join.assert_awaited_once_with(
        TargetUser(
            discord_id="3",
            username="bob",
            display_name="Bob",
            roles=(5, 6),
        )
    )

    bot.membership.on_member_join.side_effect = RuntimeError("join failure")
    await cog.on_member_join(member)  # swallowed


async def test_on_member_join_without_guild_id_accepts_any_guild(make_settings) -> None:
    settings = make_settings(guild_id=None)
    bot = _bot(settings)
    cog = ListenersCog(bot)  # type: ignore[arg-type]
    await cog.on_member_join(FakeMember(id=3, guild_id=999))
    bot.membership.on_member_join.assert_awaited_once()


async def test_on_member_remove_filters_and_swallows_errors(make_settings) -> None:
    settings = make_settings(guild_id=111)
    bot = _bot(settings)
    cog = ListenersCog(bot)  # type: ignore[arg-type]
    await cog.on_member_remove(FakeMember(id=1, guild_id=999))
    bot.membership.on_member_leave.assert_not_awaited()

    member = FakeMember(id=4, name="carol", roles=(1,), guild_id=111)
    await cog.on_member_remove(member)
    bot.membership.on_member_leave.assert_awaited_once_with(
        TargetUser(
            discord_id="4",
            username="carol",
            display_name="carol",
            roles=(1,),
        )
    )
    bot.membership.on_member_leave.side_effect = RuntimeError("leave failure")
    await cog.on_member_remove(member)  # swallowed


async def test_on_member_update_role_loss_only_when_watched(make_settings) -> None:
    settings = make_settings(guild_id=111, watch_role_ids=frozenset({2, 9}))
    bot = _bot(settings)
    cog = ListenersCog(bot)  # type: ignore[arg-type]

    # Wrong guild and bot/no removal are ignored.
    await cog.on_member_update(
        FakeMember(id=1, roles=(2,), guild_id=999),
        FakeMember(id=1, roles=(), guild_id=999),
    )
    await cog.on_member_update(
        FakeMember(id=1, roles=(2,), guild_id=111),
        FakeMember(id=1, roles=(2, 3), guild_id=111),
    )
    # Removed role not in WATCH_ROLE_IDS is ignored.
    await cog.on_member_update(
        FakeMember(id=1, roles=(2, 3), guild_id=111),
        FakeMember(id=1, roles=(2,), guild_id=111),
    )
    bot.membership.on_member_role_lost.assert_not_awaited()

    before = FakeMember(id=5, name="dave", roles=(1, 2, 3), guild_id=111)
    after = FakeMember(id=5, name="dave", roles=(1, 3), guild_id=111)
    await cog.on_member_update(before, after)
    bot.membership.on_member_role_lost.assert_awaited_once()
    args = bot.membership.on_member_role_lost.await_args.args
    assert args[0].discord_id == "5"
    assert args[1] == {2}
    assert args[2] == {1, 3}

    bot.membership.on_member_role_lost.side_effect = RuntimeError("role failure")
    before2 = FakeMember(id=5, name="dave", roles=(1, 9), guild_id=111)
    after2 = FakeMember(id=5, name="dave", roles=(1,), guild_id=111)
    await cog.on_member_update(before2, after2)  # swallowed


async def test_on_member_update_no_watch_roles_is_noop(make_settings) -> None:
    settings = make_settings(guild_id=111, watch_role_ids=frozenset())
    bot = _bot(settings)
    cog = ListenersCog(bot)  # type: ignore[arg-type]
    await cog.on_member_update(
        FakeMember(id=5, roles=(1, 2), guild_id=111),
        FakeMember(id=5, roles=(1,), guild_id=111),
    )
    bot.membership.on_member_role_lost.assert_not_awaited()
