"""Integration smoke test for shared fixtures and repository/client wiring.

Full end-to-end onboarding/kick/guestpass/suspension flows live in
``tests/integration/test_lifecycle.py``.
"""

from __future__ import annotations

from usherr.clients.jellyfin import JellyfinClient
from usherr.clients.questorr import QuestorrClient
from usherr.clients.seerr import SeerrClient
from usherr.clients.wizarr import WizarrClient
from usherr.state import Repository


async def test_settings_repository_and_clients_wire_together(
    settings, fake_clock, fake_notifier
) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        user = await repo.upsert_user(
            discord_user_id="1",
            discord_username="alice",
            discord_display_name="Alice",
            status="pending",
            source="command",
        )
        assert user["discord_user_id"] == "1"
        assert fake_clock.iso() == "2026-01-01T12:00:00+00:00"
        assert await fake_notifier.send_dm("1", "hello") is True
        assert fake_notifier.dms[0]["text"] == "hello"
        assert WizarrClient(None, settings).settings is settings  # type: ignore[arg-type]
        assert JellyfinClient(None, settings).settings is settings  # type: ignore[arg-type]
        assert SeerrClient(None, settings).settings is settings  # type: ignore[arg-type]
        assert QuestorrClient(None, settings).settings is settings  # type: ignore[arg-type]
    finally:
        await repo.close()
