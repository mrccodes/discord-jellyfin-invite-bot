"""Business services that orchestrate repository, clients and notifications."""

from __future__ import annotations

from typing import Any

from ..models import TargetUser


def discord_payload(target: TargetUser) -> dict[str, Any]:
    """Serialize a TargetUser into the Discord event payload shape."""
    return {
        "id": str(target.discord_id),
        "username": target.username,
        "display_name": target.display_name,
        "roles": [str(role) for role in target.roles],
    }


__all__ = ["discord_payload"]
