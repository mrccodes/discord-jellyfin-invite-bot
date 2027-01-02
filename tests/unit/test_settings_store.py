from __future__ import annotations

import json
from pathlib import Path

import pytest

import usherr.i18n as i18n_module
import usherr.settings_store as settings_store_module
from usherr.config import ConfigError, load_bootstrap_settings
from usherr.secrets import SecretKeyError, SecretStore
from usherr.settings_store import (
    ENV_TO_KEY,
    REQUIRED_SETTING_KEYS,
    SECRET_KEYS,
    SETTING_KEYS,
    SETTING_META,
    ConfigStore,
)
from usherr.state import Repository

KEY = "A" * 32


async def _store(
    repo: Repository, env: dict[str, str], key: str | None = None
) -> tuple[ConfigStore, object]:
    store = ConfigStore(repo, SecretStore(key), env=env)
    settings = await store.initialize()
    return store, settings


async def test_main_branch_env_seeding_and_removed_v1_aliases(
    repository: Repository, base_env: dict[str, str]
) -> None:
    env = dict(base_env)
    env.update(
        {
            "MEMBER_ROLE_ID": "999999999999999999",
            "SELF_SERVE": "false",
            "WATCH_ROLE_IDS": "777,888",
            "MAX_DURATION_DAYS": "not-an-int",
            "GUESTPASS_EXPIRY_ACTION": "bogus",
            "KICK_DELETE_SEERR": "maybe",
            "WEBHOOKS_FILE": "/etc/usherr/hooks.yaml",
        }
    )
    store = ConfigStore(repository, SecretStore(), env=env)
    settings = await store.initialize()

    assert settings.discord_token == "test-discord-token"
    assert settings.guild_id == 111111111111111111
    assert settings.invites_channel_id == 222222222222222222
    assert settings.auto_invite is True
    assert settings.onboarding_role_id == 333333333333333333
    assert settings.user_default_discord_role_id == 333333333333333333
    assert settings.member_role_id == 999999999999999999
    assert settings.allowed_role_ids == frozenset({444, 555})
    assert settings.admin_channel_id == 666666666666666666
    assert settings.wizarr_url == "http://wizarr.local:5690"
    assert settings.wizarr_public_url == "https://join.example.test"
    assert settings.wizarr_api_key == "wizarr-api-key"
    assert settings.wizarr_server_ids == (1, 2)
    assert settings.wizarr_library_ids == (10, 20)
    assert settings.wizarr_expires_days == 7
    assert settings.wizarr_duration == "unlimited"
    assert settings.wizarr_allow_downloads is False
    assert settings.wizarr_allow_live_tv is True
    assert settings.jellyfin_url == "http://jellyfin.local:8096"
    assert settings.jellyfin_api_key == "jellyfin-api-key"
    assert settings.seerr_url == "http://seerr.local:5055"
    assert settings.seerr_api_key == "seerr-api-key"
    assert settings.questorr_url == "http://questorr.local:3000"
    assert settings.questorr_username == "questorr-admin"
    assert settings.questorr_password == "questorr-password"
    assert settings.poll_interval == 45
    assert settings.data_dir == Path(base_env["DATA_DIR"])
    assert settings.log_level == "DEBUG"

    # v1-only env aliases are no longer seeded; feature defaults remain.
    assert settings.self_serve is True
    assert settings.watch_role_ids == frozenset()
    assert settings.max_duration_days == 365
    assert settings.guestpass_expiry_action == "disable"
    assert settings.kick_delete_seerr is True
    rows = await repository.get_settings_map()
    assert "onboarding.self_serve" not in rows
    assert "roles.watch_role_ids" not in rows
    assert "lifecycle.max_duration_days" not in rows
    assert "lifecycle.guestpass_expiry_action" not in rows
    assert "lifecycle.kick_delete_seerr" not in rows
    assert settings.setting_sources["discord.token"] == "env"
    assert settings.setting_sources["onboarding.auto_invite"] == "env"

    seeded = store.seeding_summary()["env_seeded"]
    assert "DISCORD_TOKEN" in seeded
    assert "WIZARR_API_KEY" in seeded
    assert "POLL_INTERVAL" in seeded
    assert "SELF_SERVE" not in seeded
    assert "WATCH_ROLE_IDS" not in seeded
    assert "MAX_DURATION_DAYS" not in seeded
    assert "GUESTPASS_EXPIRY_ACTION" not in seeded
    assert "KICK_DELETE_SEERR" not in seeded


def test_removed_v1_aliases_absent_from_env_map() -> None:
    for name in (
        "SELF_SERVE",
        "WATCH_ROLE_IDS",
        "MAX_DURATION_DAYS",
        "GUESTPASS_EXPIRY_ACTION",
        "KICK_DELETE_SEERR",
        "WEBHOOKS_FILE",
    ):
        assert name not in ENV_TO_KEY
    for key in (
        "onboarding.self_serve",
        "roles.watch_role_ids",
        "lifecycle.max_duration_days",
        "lifecycle.guestpass_expiry_action",
        "lifecycle.kick_delete_seerr",
    ):
        assert key in SETTING_KEYS
    assert set(SETTING_META) <= set(SETTING_KEYS)
    assert set(SECRET_KEYS) <= set(SETTING_KEYS)
    assert set(REQUIRED_SETTING_KEYS) <= set(SETTING_KEYS)


@pytest.mark.parametrize(
    ("hide_value", "expected"),
    [
        (None, True),
        ("", True),
        ("true", True),
        ("TRUE", True),
        ("1", True),
        ("false", False),
        ("0", False),
        ("off", False),
    ],
)
async def test_legacy_hide_compat_seeding(
    repository: Repository,
    base_env: dict[str, str],
    hide_value: str | None,
    expected: bool,
) -> None:
    env = dict(base_env)
    if hide_value is None:
        env.pop("HIDE_INVITE_CHANNEL", None)
    else:
        env["HIDE_INVITE_CHANNEL"] = hide_value
    store = ConfigStore(repository, SecretStore(), env=env)
    settings = await store.initialize()
    rows = await repository.get_settings_map()
    if expected:
        assert "legacy.hide_channels_after_onboarding" in rows
        assert settings.legacy_hide_channels == (222222222222222222,)
        assert settings.hide_invite_channel is True
        assert store.seeding_summary()["legacy_hide_compat"] is True
        if hide_value:
            assert "HIDE_INVITE_CHANNEL" in store.seeding_summary()["env_seeded"]
        else:
            assert "HIDE_INVITE_CHANNEL" not in store.seeding_summary()["env_seeded"]
    else:
        assert "legacy.hide_channels_after_onboarding" not in rows
        assert settings.legacy_hide_channels == ()
        assert settings.hide_invite_channel is False
        assert store.seeding_summary()["legacy_hide_compat"] is False


async def test_legacy_hide_compat_not_seeded_without_valid_invites_channel(
    repository: Repository, base_env: dict[str, str]
) -> None:
    env = dict(base_env)
    env.pop("HIDE_INVITE_CHANNEL", None)
    env.pop("INVITES_CHANNEL_ID", None)
    store = ConfigStore(repository, SecretStore(), env=env)
    settings = await store.initialize()
    assert settings.legacy_hide_channels == ()
    assert "legacy.hide_channels_after_onboarding" not in await repository.get_settings_map()


async def test_legacy_hide_compat_respects_existing_ui_row(
    repository: Repository, base_env: dict[str, str]
) -> None:
    store, settings = await _store(repository, base_env)
    assert settings.legacy_hide_channels == (222222222222222222,)
    await store.set_value("legacy.hide_channels_after_onboarding", [])
    store2 = ConfigStore(repository, SecretStore(), env=base_env)
    settings2 = await store2.initialize()
    assert settings2.legacy_hide_channels == ()
    assert settings2.hide_invite_channel is False
    assert store2.seeding_summary()["legacy_hide_compat"] is False


async def test_ui_values_win_over_environment_on_restart(
    repository: Repository, base_env: dict[str, str]
) -> None:
    store, settings = await _store(repository, base_env)
    assert settings.discord_token == "test-discord-token"
    updated = await store.set_value("discord.token", "  ui-token  ")
    assert updated.discord_token == "ui-token"
    updated = await store.set_values(
        {"onboarding.auto_invite": "false", "wizarr.server_ids": ["3", 4]}
    )
    assert updated.auto_invite is False
    assert updated.wizarr_server_ids == (3, 4)

    row = await repository.get_setting("discord.token")
    assert row is not None and row["source"] == "ui"

    store2 = ConfigStore(repository, SecretStore(), env=base_env)
    settings2 = await store2.initialize()
    assert settings2.discord_token == "ui-token"
    assert settings2.auto_invite is False
    assert settings2.wizarr_server_ids == (3, 4)
    rows = await repository.get_settings_map()
    assert rows["discord.token"]["source"] == "ui"
    assert rows["onboarding.auto_invite"]["source"] == "ui"


async def test_grouped_view_masks_secrets_and_exposes_metadata(
    repository: Repository, base_env: dict[str, str]
) -> None:
    store, _ = await _store(repository, base_env)
    grouped = await store.grouped_view()
    assert {"discord", "roles", "onboarding", "wizarr", "jellyfin", "seerr", "questorr"} <= set(
        grouped
    )
    entries = {entry["key"]: entry for group in grouped.values() for entry in group}
    token_entry = entries["discord.token"]
    assert token_entry["value"] == "••••oken"
    assert token_entry["configured"] is True
    assert token_entry["source"] == "env"
    assert token_entry["required"] is True
    assert token_entry["encrypted"] is False
    assert token_entry["label"] == "Discord Bot Token"
    assert token_entry["help"]

    assert entries["wizarr.api_key"]["value"] == "••••-key"
    server_ids = entries["wizarr.server_ids"]
    assert server_ids["value"] == [1, 2]
    assert entries["roles.allowed_role_ids"]["value"] == [444, 555]
    assert entries["onboarding.auto_invite"]["value"] is True
    assert entries["webui.port"]["value"] == 8701
    assert entries["webui.port"]["source"] == "default"
    assert entries["webui.port"]["readonly"] is True
    assert entries["security.encryption_key"]["readonly"] is True
    assert entries["discord.token"]["readonly"] is False
    assert entries["security.encryption_key"]["configured"] is False
    assert entries["legacy.hide_channels_after_onboarding"]["value"] == [222222222222222222]
    assert entries["legacy.hide_channels_after_onboarding"]["required"] is False


async def test_grouped_view_masks_undecryptable_secret(
    repository: Repository, base_env: dict[str, str]
) -> None:
    store, _ = await _store(repository, base_env)
    await repository.set_setting("wizarr.api_key", "v1:bad:cipher", encrypted=1, source="ui")
    grouped = await store.grouped_view()
    entries = {entry["key"]: entry for group in grouped.values() for entry in group}
    assert entries["wizarr.api_key"]["value"] == "••••"
    assert entries["wizarr.api_key"]["configured"] is True


async def test_reveal_secret_and_encryption_status(
    repository: Repository, base_env: dict[str, str]
) -> None:
    env = dict(base_env)
    env["USHERR_ENCRYPTION_KEY"] = KEY
    store, _ = await _store(repository, env, key=KEY)
    assert await store.reveal_secret("discord.token") == "test-discord-token"
    assert await store.reveal_secret("wizarr.api_key") == "wizarr-api-key"
    with pytest.raises(ValueError, match="not a secret"):
        await store.reveal_secret("wizarr.url")
    await repository.delete_setting("jellyfin.api_key")
    assert await store.reveal_secret("jellyfin.api_key") is None

    status = store.encryption_status(await repository.get_settings_map())
    assert status == {
        "enabled": True,
        "key_configured": True,
        "plaintext_secrets": 0,
        "encrypted_secrets": 4,
    }
    rows = await repository.get_settings_map()
    assert rows["discord.token"]["encrypted"] == 1
    assert rows["discord.token"]["value"].startswith("v1:")
    grouped = await store.grouped_view()
    entries = {entry["key"]: entry for group in grouped.values() for entry in group}
    assert entries["discord.token"]["encrypted"] is True
    assert entries["discord.token"]["value"] == "••••oken"
    assert entries["security.encryption_key"]["configured"] is True
    assert entries["security.encryption_key"]["value"] == "••••" + KEY[-4:]
    assert entries["security.encryption_key"]["source"] == "env"


async def test_enable_encryption_converts_plaintext_idempotently(
    repository: Repository, base_env: dict[str, str]
) -> None:
    plain_store, settings = await _store(repository, base_env)
    status = plain_store.encryption_status()
    assert status["enabled"] is False
    assert status["plaintext_secrets"] == 5
    with pytest.raises(SecretKeyError, match="not configured"):
        await plain_store.enable_encryption()

    env = dict(base_env)
    env["USHERR_ENCRYPTION_KEY"] = KEY
    keyed = ConfigStore(repository, SecretStore(KEY), env=env)
    keyed_settings = await keyed.initialize()
    assert keyed_settings.wizarr_api_key == "wizarr-api-key"
    converted = await keyed.enable_encryption()
    assert converted == 5
    assert await keyed.enable_encryption() == 0
    rows = await repository.get_settings_map()
    for key in SECRET_KEYS:
        assert rows[key]["encrypted"] == 1
    assert keyed.encryption_status()["plaintext_secrets"] == 0
    assert keyed.encryption_status()["encrypted_secrets"] == 5
    reloaded = await keyed.get_settings()
    assert reloaded.discord_token == settings.discord_token
    assert reloaded.questorr_password == "questorr-password"
    assert await keyed.reveal_secret("discord.token") == "test-discord-token"


async def test_validate_current_clears_seed_error_after_valid_ui_save(
    repository: Repository, base_env: dict[str, str]
) -> None:
    env = dict(base_env)
    env["POLL_INTERVAL"] = "5"
    store = ConfigStore(repository, SecretStore(), env=env)
    with pytest.raises(ConfigError) as exc_info:
        await store.initialize()
    assert any("POLL_INTERVAL" in error for error in exc_info.value.errors)
    assert await repository.get_setting("lifecycle.poll_interval") is None
    errors = await store.validate_current()
    assert any("POLL_INTERVAL" in error for error in errors)

    await store.set_value("lifecycle.poll_interval", 30)
    assert await store.validate_current() == []


async def test_enable_encryption_encrypts_webhook_secrets_and_sensitive_headers(
    repository: Repository, base_env: dict[str, str]
) -> None:
    plain_store, _ = await _store(repository, base_env)
    created = await repository.create_webhook(
        name="encrypt-me",
        enabled=1,
        url="https://hooks.test/encrypt",
        events='["user.mapped"]',
        headers={
            "Authorization": "Bearer plain-token",
            "X-Trace": "trace-value",
            "X-Token": "${ENV_TOKEN}",
        },
        secret="plain-signing-secret",
    )
    before = plain_store.encryption_status()
    assert before["enabled"] is False
    assert before["plaintext_secrets"] == 7

    env = dict(base_env)
    env["USHERR_ENCRYPTION_KEY"] = KEY
    keyed = ConfigStore(repository, SecretStore(KEY), env=env)
    await keyed.initialize()
    converted = await keyed.enable_encryption()
    assert converted == 7
    assert await keyed.enable_encryption() == 0
    row = await repository.get_webhook(int(created["id"]))
    assert row is not None
    assert str(row["secret"]).startswith("v1:")
    assert "plain-signing-secret" not in str(row["secret"])
    headers = json.loads(row["headers"])
    assert headers["Authorization"]["__encrypted__"].startswith("v1:")
    assert headers["X-Trace"] == "trace-value"
    assert headers["X-Token"] == "${ENV_TOKEN}"
    after = keyed.encryption_status()
    assert after["plaintext_secrets"] == 0
    assert after["encrypted_secrets"] == 7


async def test_validate_current_reports_bootstrap_seed_and_db_errors(
    repository: Repository, base_env: dict[str, str]
) -> None:
    store, _ = await _store(repository, base_env)
    assert await store.validate_current() == []

    await repository.delete_setting("discord.token")
    await repository.set_setting("jellyfin.url", '"not-a-url"', source="ui")
    errors = await store.validate_current()
    joined = "\n".join(errors)
    assert "missing required setting 'discord.token'" in joined
    assert "setting 'jellyfin.url' (JELLYFIN_URL) must be an http(s) URL" in joined

    bad_env = dict(base_env)
    bad_env["USHERR_ENCRYPTION_KEY"] = "too-short"
    bad_store = ConfigStore(repository, SecretStore(), env=bad_env)
    errors = await bad_store.validate_current()
    assert any("USHERR_ENCRYPTION_KEY" in error for error in errors)


async def test_initialize_rejects_invalid_bootstrap_env(
    repository: Repository, base_env: dict[str, str]
) -> None:
    env = dict(base_env)
    env["USHERR_ENCRYPTION_KEY"] = "bad-key"
    store = ConfigStore(repository, SecretStore(), env=env)
    with pytest.raises(ConfigError) as exc_info:
        await store.initialize()
    assert any("USHERR_ENCRYPTION_KEY" in error for error in exc_info.value.errors)


async def test_initialize_reports_invalid_env_values_without_seeding(
    repository: Repository, base_env: dict[str, str]
) -> None:
    env = dict(base_env)
    env["GUILD_ID"] = "not-an-int"
    env["WIZARR_URL"] = "ftp://bad"
    env["POLL_INTERVAL"] = "5"
    env["DISCORD_TOKEN"] = ""
    store = ConfigStore(repository, SecretStore(), env=env)
    with pytest.raises(ConfigError) as exc_info:
        await store.initialize()
    joined = "\n".join(exc_info.value.errors)
    assert "env GUILD_ID" in joined
    assert "env WIZARR_URL" in joined
    assert "env POLL_INTERVAL" in joined
    assert "missing required setting 'discord.token' (DISCORD_TOKEN)" in joined
    rows = await repository.get_settings_map()
    assert "discord.guild_id" not in rows
    assert "wizarr.url" not in rows
    assert "lifecycle.poll_interval" not in rows


async def test_bulk_autosave_and_validation_errors_are_atomic(
    repository: Repository, base_env: dict[str, str]
) -> None:
    store, _ = await _store(repository, base_env)
    updated = await store.set_values(
        {
            "discord.admin_channel_id": "",
            "discord.member_role_id": 777,
            "wizarr.url": "https://wizarr.example.test/",
            "wizarr.expires_days": "null",
            "lifecycle.poll_interval": "60",
            "lifecycle.max_duration_days": 30,
            "lifecycle.guestpass_expiry_action": "delete",
            "lifecycle.kick_delete_seerr": "false",
            "onboarding.self_serve": "no",
            "roles.watch_role_ids": "1, 2",
            "legacy.hide_channels_after_onboarding": [9],
        }
    )
    assert updated.admin_channel_id is None
    assert updated.member_role_id == 777
    assert updated.wizarr_url == "https://wizarr.example.test"
    assert updated.wizarr_expires_days is None
    assert updated.max_duration_days == 30
    assert updated.guestpass_expiry_action == "delete"
    assert updated.kick_delete_seerr is False
    assert updated.self_serve is False
    assert updated.watch_role_ids == frozenset({1, 2})
    assert updated.legacy_hide_channels == (9,)
    assert updated.setting_sources["wizarr.url"] == "ui"

    before = await repository.get_settings_map()
    with pytest.raises(ConfigError) as exc_info:
        await store.set_values(
            {
                "wizarr.url": "not-a-url",
                "wizarr.expires_days": 5,
                "wizarr.duration": "",
                "lifecycle.poll_interval": 5,
                "lifecycle.max_duration_days": 0,
                "lifecycle.guestpass_expiry_action": "keep",
                "webui.port": 70000,
                "discord.token": "should-not-save",
            }
        )
    errors = "\n".join(exc_info.value.errors)
    assert "must be an http(s) URL" in errors
    assert "wizarr.expires_days" in errors
    assert "wizarr.duration" in errors
    assert "poll_interval" in errors
    assert "max_duration_days" in errors
    assert "guestpass_expiry_action" in errors
    assert "webui.port" in errors
    after = await repository.get_settings_map()
    assert after == before

    with pytest.raises(ConfigError) as exc_info:
        await store.set_values({"unknown.key": 1, "discord.guild_id": "abc"})
    joined = "\n".join(exc_info.value.errors)
    assert "unknown setting key" in joined
    assert "setting 'discord.guild_id'" in joined

    with pytest.raises(ValueError, match="bootstrap-only"):
        await store.set_value("security.encryption_key", "x")
    with pytest.raises(ValueError, match="unknown setting key"):
        await store.set_value("not.a.key", 1)
    with pytest.raises(ValueError, match="unknown setting key"):
        store._validate_key("not.a.key")
    with pytest.raises(ValueError, match="bootstrap-only"):
        store._validate_key("security.encryption_key")


async def test_coercion_edge_cases(repository: Repository, base_env: dict[str, str]) -> None:
    store, _ = await _store(repository, base_env)
    updated = await store.set_values(
        {
            "discord.guild_id": "0",
            "discord.invites_channel_id": 42,
            "onboarding.auto_invite": 0,
            "onboarding.self_serve": 1,
            "wizarr.allow_downloads": True,
            "wizarr.allow_live_tv": "0",
            "wizarr.library_ids": [5, "6"],
            "wizarr.expires_days": "",
            "wizarr.duration": "unlimited",
            "questorr.password": "  pw  ",
            "roles.allowed_role_ids": None,
        }
    )
    assert updated.guild_id is None
    assert updated.invites_channel_id == 42
    assert updated.auto_invite is False
    assert updated.self_serve is True
    assert updated.wizarr_allow_downloads is True
    assert updated.wizarr_allow_live_tv is False
    assert updated.wizarr_library_ids == (5, 6)
    assert updated.wizarr_expires_days == 1
    assert updated.questorr_password == "pw"
    assert updated.allowed_role_ids == frozenset()

    with pytest.raises(ConfigError):
        await store.set_values({"onboarding.auto_invite": "maybe"})
    with pytest.raises(ConfigError):
        await store.set_values({"wizarr.expires_days": 7.5})
    with pytest.raises(ConfigError):
        await store.set_values({"discord.guild_id": True})
    with pytest.raises(ConfigError):
        await store.set_values({"roles.watch_role_ids": ["x"]})
    with pytest.raises(ConfigError):
        await store.set_values({"roles.watch_role_ids": [True]})
    with pytest.raises(ConfigError):
        await store.set_values({"onboarding.auto_invite": 2})
    with pytest.raises(ConfigError):
        await store.set_values({"roles.allowed_role_ids": {"bad": 1}})


def test_load_bootstrap_settings_defaults_and_validation(tmp_path: Path) -> None:
    settings = load_bootstrap_settings({"DATA_DIR": str(tmp_path / "d")})
    assert settings.data_dir == tmp_path / "d"
    assert settings.web_ui_port == 8701
    assert settings.encryption_key is None
    assert settings.log_level == "INFO"

    valid = load_bootstrap_settings(
        {
            "DATA_DIR": str(tmp_path / "d"),
            "WEB_UI_PORT": "9001",
            "USHERR_ENCRYPTION_KEY": KEY,
            "LOG_LEVEL": "debug",
        }
    )
    assert valid.web_ui_port == 9001
    assert valid.encryption_key == KEY
    assert valid.log_level == "DEBUG"

    with pytest.raises(ConfigError) as exc_info:
        load_bootstrap_settings(
            {
                "WEB_UI_PORT": "abc",
                "USHERR_ENCRYPTION_KEY": "bad",
                "LOG_LEVEL": "LOUD",
            }
        )
    joined = "\n".join(exc_info.value.errors)
    assert "WEB_UI_PORT must be an integer" in joined
    assert "USHERR_ENCRYPTION_KEY" in joined
    assert "LOG_LEVEL must be one of" in joined

    with pytest.raises(ConfigError) as exc_info:
        load_bootstrap_settings({"WEB_UI_PORT": "70000"})
    assert "WEB_UI_PORT must be an integer between 1 and 65535" in str(exc_info.value)


async def test_locale_settings_defaults_and_metadata(
    repository: Repository, base_env: dict[str, str]
) -> None:
    store, settings = await _store(repository, base_env)
    assert settings.default_locale == "en"
    assert settings.discord_locale == "en"
    assert SETTING_KEYS["webui.default_locale"] == ("str", "en", "webui")
    assert SETTING_KEYS["discord.locale"] == ("str", "en", "discord")
    for key in ("webui.default_locale", "discord.locale"):
        meta = SETTING_META[key]
        assert meta["label"]
        assert "independent" in meta["help"].lower()
    grouped = await store.grouped_view()
    entries = {entry["key"]: entry for group in grouped.values() for entry in group}
    assert entries["webui.default_locale"]["value"] == "en"
    assert entries["discord.locale"]["value"] == "en"
    assert any(entry["key"] == "webui.default_locale" for entry in grouped["webui"])
    assert any(entry["key"] == "discord.locale" for entry in grouped["discord"])


async def test_locale_settings_validation_rejects_unknown_tags(
    repository: Repository, base_env: dict[str, str]
) -> None:
    store, _ = await _store(repository, base_env)
    for key in ("webui.default_locale", "discord.locale"):
        with pytest.raises(ConfigError) as exc_info:
            await store.set_value(key, "fr-FR")
        message = "\n".join(exc_info.value.errors)
        assert key in message
        assert "en" in message
        assert await repository.get_setting(key) is None
    assert await store.validate_current() == []


async def test_locale_settings_accept_shipped_tags_and_localize_errors(
    repository: Repository,
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings_store_module, "available_locales", lambda: ["de-DE", "en"])
    monkeypatch.setattr(
        i18n_module,
        "_CATALOGS",
        {
            "en": {
                "api": {
                    "validation": {
                        "locale": "setting '{{setting}}' must be one of: {{locales}}",
                    }
                }
            },
            "de-DE": {
                "api": {
                    "validation": {
                        "locale": ("Einstellung '{{setting}}' muss eines von: {{locales}} sein"),
                    }
                }
            },
        },
    )
    store, settings = await _store(repository, base_env)
    updated = await store.set_value("webui.default_locale", "de-DE")
    assert updated.default_locale == "de-DE"
    assert updated.discord_locale == "en"
    assert await repository.get_setting("discord.locale") is None

    updated = await store.set_value("discord.locale", "de-DE")
    assert updated.discord_locale == "de-DE"

    localized = settings_store_module._validate_typed("webui.default_locale", "fr", locale="de-DE")
    assert localized == ["Einstellung 'webui.default_locale' muss eines von: de-DE, en sein"]
    english = settings_store_module._validate_typed("discord.locale", "fr")
    assert english == ["setting 'discord.locale' must be one of: de-DE, en"]
    assert settings_store_module._validate_typed("webui.default_locale", "en") == []
    assert settings_store_module._validate_typed("discord.locale", "de-DE") == []


async def test_localized_setting_metadata_and_validation_errors(
    repository: Repository,
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    synth = "qaa-QZ"
    monkeypatch.setattr(
        i18n_module,
        "_CATALOGS",
        {
            "en": {"api": {}},
            synth: {
                "api": {
                    "settings": {
                        "discord": {
                            "token": {
                                "help": "QAA-TOKEN-HELP",
                                "label": "QAA-TOKEN-LABEL",
                            }
                        }
                    },
                    "validation": {
                        "requiredMissing": "QAA-MISSING '{{setting}}'{{env}}",
                        "url": "QAA-URL '{{setting}}'{{env}}",
                    },
                }
            },
        },
    )
    store, _ = await _store(repository, base_env)
    grouped = await store.grouped_view(locale=synth)
    entries = {entry["key"]: entry for group in grouped.values() for entry in group}
    assert entries["discord.token"]["label"] == "QAA-TOKEN-LABEL"
    assert entries["discord.token"]["help"] == "QAA-TOKEN-HELP"
    # Keys without a catalog entry fall back to the English SETTING_META text.
    assert entries["webui.port"]["label"] == "Web UI Port"
    assert entries["webui.port"]["help"] == "Bootstrap port for the Web UI (WEB_UI_PORT)."

    english = await store.grouped_view()
    english_entries = {entry["key"]: entry for group in english.values() for entry in group}
    assert english_entries["discord.token"]["label"] == "Discord Bot Token"
    assert (
        english_entries["discord.token"]["help"] == "Bot token from the Discord Developer Portal."
    )

    with pytest.raises(ConfigError) as exc_info:
        await store.set_values({"wizarr.url": "ftp://bad"}, locale=synth)
    assert exc_info.value.errors == ["QAA-URL 'wizarr.url' (WIZARR_URL)"]
    with pytest.raises(ConfigError) as exc_info:
        await store.set_values({"discord.token": ""}, locale=synth)
    assert exc_info.value.errors == ["QAA-MISSING 'discord.token' (DISCORD_TOKEN)"]


async def test_locale_settings_are_independent(
    repository: Repository,
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings_store_module, "available_locales", lambda: ["de-DE", "en"])
    store, settings = await _store(repository, base_env)
    assert settings.default_locale == "en"
    assert settings.discord_locale == "en"

    updated = await store.set_value("webui.default_locale", "de-DE")
    assert updated.default_locale == "de-DE"
    assert updated.discord_locale == "en"
    assert "discord.locale" not in await repository.get_settings_map()

    updated = await store.set_value("discord.locale", "de-DE")
    assert updated.default_locale == "de-DE"
    assert updated.discord_locale == "de-DE"

    updated = await store.set_value("webui.default_locale", "en")
    assert updated.default_locale == "en"
    assert updated.discord_locale == "de-DE"

    store2 = ConfigStore(repository, SecretStore(), env=base_env)
    reloaded = await store2.initialize()
    assert reloaded.default_locale == "en"
    assert reloaded.discord_locale == "de-DE"
