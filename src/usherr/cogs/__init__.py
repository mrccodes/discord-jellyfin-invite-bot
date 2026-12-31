"""Discord cogs and shared Discord-facing helpers."""

from __future__ import annotations

from typing import Any

from ..models import OperationResult, TargetUser


def to_target_user(user: Any) -> TargetUser:
    """Convert a discord.py user/member-like object into a plain TargetUser."""
    uid = getattr(user, "id", "")
    name = str(getattr(user, "name", "") or "")
    display_name = str(getattr(user, "display_name", "") or name)
    raw_roles = getattr(user, "roles", ()) or ()
    roles: list[int] = []
    for role in raw_roles:
        role_id = getattr(role, "id", role)
        try:
            roles.append(int(role_id))
        except (TypeError, ValueError):
            continue
    return TargetUser(
        discord_id=str(uid),
        username=name,
        display_name=display_name,
        roles=tuple(roles),
        in_guild=bool(getattr(user, "in_guild", True)),
        is_bot=bool(getattr(user, "bot", False)),
    )


def ephemeral_text(result: OperationResult) -> str:
    """Return the user-facing response for an OperationResult, capped to 1900 chars."""
    text = result.user_facing or result.format_report()
    return text[:1900]


def is_guild_admin(interaction: Any) -> bool:
    """Return True when the interaction user has manage_guild or administrator."""
    perms = getattr(getattr(interaction, "user", None), "guild_permissions", None)
    manage = bool(getattr(perms, "manage_guild", False))
    admin = bool(getattr(perms, "administrator", False))
    return manage or admin


__all__ = ["ephemeral_text", "is_guild_admin", "to_target_user"]
