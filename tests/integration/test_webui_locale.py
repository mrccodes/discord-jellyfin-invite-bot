from __future__ import annotations

import httpx
import pytest

import usherr.i18n as i18n_module
from usherr.config import load_bootstrap_settings
from usherr.webui.runtime import UsherrRuntime

SYNTH_LOCALE = "qaa-QZ"

_SYNTH_API = {
    "session": {"invalidCredentials": "QAA-BAD-CREDENTIALS"},
    "settings": {
        "discord": {
            "token": {
                "help": "QAA-TOKEN-HELP",
                "label": "QAA-TOKEN-LABEL",
            }
        }
    },
}


async def test_webui_locale_header_end_to_end(
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key, value in base_env.items():
        monkeypatch.setenv(key, value)
    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    try:
        monkeypatch.setattr(
            i18n_module,
            "_CATALOGS",
            {
                "en": {"api": {}},
                SYNTH_LOCALE: {"api": _SYNTH_API},
            },
        )
        transport = httpx.ASGITransport(app=runtime.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://usherr.test") as client:
            bootstrap = await client.post(
                "/api/auth/bootstrap",
                json={"username": "admin", "password": "admin-password-123"},
            )
            assert bootstrap.status_code == 200, bootstrap.text

            english_settings = await client.get("/api/settings")
            assert english_settings.status_code == 200
            english_entries = {
                entry["key"]: entry
                for group in english_settings.json()["groups"].values()
                for entry in group
            }
            assert english_entries["discord.token"]["label"] == "Discord Bot Token"

            localized_settings = await client.get(
                "/api/settings", headers={"X-Usherr-Locale": SYNTH_LOCALE}
            )
            assert localized_settings.status_code == 200
            localized_entries = {
                entry["key"]: entry
                for group in localized_settings.json()["groups"].values()
                for entry in group
            }
            assert localized_entries["discord.token"]["label"] == "QAA-TOKEN-LABEL"
            assert localized_entries["discord.token"]["help"] == "QAA-TOKEN-HELP"

            bad_login_localized = await client.post(
                "/api/auth/login",
                json={"username": "admin", "password": "wrong-password-123"},
                headers={"X-Usherr-Locale": SYNTH_LOCALE},
            )
            assert bad_login_localized.status_code == 401
            assert bad_login_localized.json()["detail"] == "QAA-BAD-CREDENTIALS"

            bad_login_default = await client.post(
                "/api/auth/login",
                json={"username": "admin", "password": "wrong-password-123"},
            )
            assert bad_login_default.status_code == 401
            assert bad_login_default.json()["detail"] == "Invalid username or password"
    finally:
        await runtime.stop()
