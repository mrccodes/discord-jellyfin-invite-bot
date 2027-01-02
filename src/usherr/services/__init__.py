"""Business services that orchestrate repository, clients and notifications."""

from __future__ import annotations

from typing import Any

from ..i18n import resolve_locale_tag
from ..models import TargetUser


def discord_payload(target: TargetUser) -> dict[str, Any]:
    """Serialize a TargetUser into the Discord event payload shape."""
    return {
        "id": str(target.discord_id),
        "username": target.username,
        "display_name": target.display_name,
        "roles": [str(role) for role in target.roles],
    }


async def user_locale(repo: Any, settings: Any, discord_id: Any) -> str:
    """Resolve the message locale for a Discord user.

    Order: stored ``users.locale`` (resolved case-insensitively with unique-base
    fallback) -> ``settings.discord_locale`` -> ``en``. Never raises; a missing
    user row or NULL locale degrades to the Discord default.
    """
    fallback = getattr(settings, "discord_locale", None)
    stored: str | None = None
    if discord_id is not None and str(discord_id).strip():
        try:
            row = await repo.get_user(str(discord_id))
        except Exception:
            row = None
        if isinstance(row, dict):
            raw = row.get("locale")
            if isinstance(raw, str) and raw.strip():
                stored = raw
    return resolve_locale_tag(stored, default=fallback if isinstance(fallback, str) else None)


__all__ = ["discord_payload", "user_locale"]
