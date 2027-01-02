"""Discord cogs and shared Discord-facing helpers."""

from __future__ import annotations

import logging
from typing import Any

from ..i18n import translate
from ..models import OperationResult, TargetUser

log = logging.getLogger("usherr.cogs")

_MISSING = "\x00usherr-missing\x00"


def _translate_with_fallback(value: str, fallback: str, **params: Any) -> str:
    if value != _MISSING:
        return value
    for name, param in params.items():
        fallback = fallback.replace("{{" + name + "}}", str(param))
    return fallback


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


def _localized_report(result: OperationResult, locale: str | None = None) -> str:
    """Build an OperationResult report using ``bot.report.*`` catalog templates."""
    lines: list[str] = []
    if result.summary:
        lines.append(result.summary)
    for step in result.steps:
        if step.skipped:
            status = _translate_with_fallback(
                translate("bot.report.status.skipped", locale=locale, default=_MISSING),
                "skipped",
            )
        elif step.ok:
            status = _translate_with_fallback(
                translate("bot.report.status.ok", locale=locale, default=_MISSING),
                "ok",
            )
        else:
            status = _translate_with_fallback(
                translate("bot.report.status.failed", locale=locale, default=_MISSING),
                "failed",
            )
        if step.detail:
            line = _translate_with_fallback(
                translate(
                    "bot.report.step_detail",
                    locale=locale,
                    default=_MISSING,
                    name=step.name,
                    status=status,
                    detail=step.detail,
                ),
                "- {{name}}: {{status}} ({{detail}})",
                name=step.name,
                status=status,
                detail=step.detail,
            )
        else:
            line = _translate_with_fallback(
                translate(
                    "bot.report.step",
                    locale=locale,
                    default=_MISSING,
                    name=step.name,
                    status=status,
                ),
                "- {{name}}: {{status}}",
                name=step.name,
                status=status,
            )
        lines.append(line)
    return "\n".join(lines)


def ephemeral_text(result: OperationResult, locale: str | None = None) -> str:
    """Return the user-facing response for an OperationResult, capped to 1900 chars.

    ``user_facing`` is used verbatim when set; otherwise the report's status
    words and step template resolve through ``bot.report.*`` in ``bot.json``
    with the exact English wording as fallback.
    """
    text = result.user_facing or _localized_report(result, locale)
    return text[:1900]


async def remember_user_locale(bot: Any, interaction: Any, locale: str) -> None:
    """Persist the acting interaction user's locale; never a command target's.

    Only ``interaction.user.id`` is written through the update-only repository
    helper. Missing repositories, users or rows are ignored and failures never
    break the interaction.
    """
    repo = getattr(bot, "repo", None)
    if repo is None:
        return
    user = getattr(interaction, "user", None)
    user_id = getattr(user, "id", None)
    if user_id is None:
        return
    try:
        await repo.set_user_locale(str(user_id), locale)
    except Exception:
        log.debug("could not remember user locale", exc_info=True)


def is_guild_admin(interaction: Any) -> bool:
    """Return True when the interaction user has manage_guild or administrator."""
    perms = getattr(getattr(interaction, "user", None), "guild_permissions", None)
    manage = bool(getattr(perms, "manage_guild", False))
    admin = bool(getattr(perms, "administrator", False))
    return manage or admin


__all__ = ["ephemeral_text", "is_guild_admin", "remember_user_locale", "to_target_user"]
