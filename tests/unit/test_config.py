from __future__ import annotations

from pathlib import Path

import pytest

from usherr.config import ConfigError, Settings, load_settings


def test_load_settings_full_valid(base_env: dict[str, str]) -> None:
    settings = load_settings(base_env)
    assert settings.discord_token == "test-discord-token"
    assert settings.guild_id == 111111111111111111
    assert settings.invites_channel_id == 222222222222222222
    assert settings.hide_invite_channel is True
    assert settings.auto_invite is True
    assert settings.user_default_discord_role_id == 333333333333333333
    assert settings.allowed_role_ids == frozenset({444, 555})
    assert settings.admin_channel_id == 666666666666666666
    assert settings.self_serve is True
    assert settings.watch_role_ids == frozenset({777, 888})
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
    assert settings.max_duration_days == 30
    assert settings.guestpass_expiry_action == "delete"
    assert settings.kick_delete_seerr is False
    assert settings.webhooks_file == Path(base_env["DATA_DIR"]) / "webhooks.yaml"


def test_load_settings_defaults_with_required_only() -> None:
    env = {
        "DISCORD_TOKEN": "token",
        "WIZARR_URL": "http://wizarr",
        "WIZARR_PUBLIC_URL": "http://public",
        "WIZARR_API_KEY": "wkey",
        "WIZARR_SERVER_IDS": "1",
        "JELLYFIN_URL": "http://jellyfin",
        "JELLYFIN_API_KEY": "jkey",
        "SEERR_URL": "http://seerr",
        "SEERR_API_KEY": "skey",
        "QUESTORR_URL": "http://questorr",
        "QUESTORR_USERNAME": "user",
        "QUESTORR_PASSWORD": "pass",
    }
    settings = load_settings(env)
    assert settings.guild_id is None
    assert settings.invites_channel_id is None
    assert settings.hide_invite_channel is True
    assert settings.auto_invite is True
    assert settings.user_default_discord_role_id is None
    assert settings.allowed_role_ids == frozenset()
    assert settings.admin_channel_id is None
    assert settings.self_serve is True
    assert settings.watch_role_ids == frozenset()
    assert settings.wizarr_server_ids == (1,)
    assert settings.wizarr_library_ids == ()
    assert settings.wizarr_expires_days == 1
    assert settings.wizarr_duration == "unlimited"
    assert settings.wizarr_allow_downloads is False
    assert settings.wizarr_allow_live_tv is False
    assert settings.poll_interval == 30
    assert settings.data_dir == Path("/data")
    assert settings.log_level == "INFO"
    assert settings.max_duration_days == 365
    assert settings.guestpass_expiry_action == "disable"
    assert settings.kick_delete_seerr is True
    assert settings.webhooks_file == Path("/data/webhooks.yaml")


def test_webhooks_file_explicit_wins() -> None:
    env = {
        "DISCORD_TOKEN": "token",
        "WIZARR_URL": "http://wizarr",
        "WIZARR_PUBLIC_URL": "http://public",
        "WIZARR_API_KEY": "wkey",
        "WIZARR_SERVER_IDS": "1",
        "JELLYFIN_URL": "http://jellyfin",
        "JELLYFIN_API_KEY": "jkey",
        "SEERR_URL": "http://seerr",
        "SEERR_API_KEY": "skey",
        "QUESTORR_URL": "http://questorr",
        "QUESTORR_USERNAME": "user",
        "QUESTORR_PASSWORD": "pass",
        "DATA_DIR": "/srv/usherr",
        "WEBHOOKS_FILE": "/etc/usherr/hooks.yaml",
    }
    settings = load_settings(env)
    assert settings.webhooks_file == Path("/etc/usherr/hooks.yaml")
    assert settings.state_path == Path("/srv/usherr/usherr.db")
    assert settings.legacy_state_path == Path("/srv/usherr/state.json")


def test_properties() -> None:
    settings = Settings(seerr_url="http://seerr.test")
    assert settings.state_path == Path("/data/usherr.db")
    assert settings.legacy_state_path == Path("/data/state.json")
    assert settings.seerr_api_url == "http://seerr.test/api/v1"
    timeout = settings.http_timeout
    assert timeout.total == 20
    assert settings.needs_member_intent is True


def test_needs_member_intent_stays_true_even_with_flags_disabled() -> None:
    env = {
        "DISCORD_TOKEN": "token",
        "WIZARR_URL": "http://wizarr",
        "WIZARR_PUBLIC_URL": "http://public",
        "WIZARR_API_KEY": "wkey",
        "WIZARR_SERVER_IDS": "1",
        "JELLYFIN_URL": "http://jellyfin",
        "JELLYFIN_API_KEY": "jkey",
        "SEERR_URL": "http://seerr",
        "SEERR_API_KEY": "skey",
        "QUESTORR_URL": "http://questorr",
        "QUESTORR_USERNAME": "user",
        "QUESTORR_PASSWORD": "pass",
        "AUTO_INVITE": "false",
        "WATCH_ROLE_IDS": "",
        "USER_DEFAULT_DISCORD_ROLE_ID": "",
    }
    settings = load_settings(env)
    assert settings.auto_invite is False
    assert settings.watch_role_ids == frozenset()
    assert settings.needs_member_intent is True


def test_whitespace_is_stripped_and_zero_ids_are_none() -> None:
    env = {
        "DISCORD_TOKEN": "  token  ",
        "GUILD_ID": " 0 ",
        "INVITES_CHANNEL_ID": " 42 ",
        "WIZARR_URL": "  http://wizarr/  ",
        "WIZARR_PUBLIC_URL": " http://public/ ",
        "WIZARR_API_KEY": "  wkey ",
        "WIZARR_SERVER_IDS": " 1 , 2 ",
        "JELLYFIN_URL": "http://jellyfin",
        "JELLYFIN_API_KEY": "jkey",
        "SEERR_URL": "http://seerr",
        "SEERR_API_KEY": "skey",
        "QUESTORR_URL": "http://questorr",
        "QUESTORR_USERNAME": " user ",
        "QUESTORR_PASSWORD": " pass ",
    }
    settings = load_settings(env)
    assert settings.discord_token == "token"
    assert settings.guild_id is None
    assert settings.invites_channel_id == 42
    assert settings.wizarr_url == "http://wizarr"
    assert settings.wizarr_api_key == "wkey"
    assert settings.wizarr_server_ids == (1, 2)
    assert settings.questorr_username == "user"
    assert settings.questorr_password == "pass"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", 1),
        ("none", None),
        ("NULL", None),
        ("1", 1),
        ("7", 7),
        ("30", 30),
    ],
)
def test_wizarr_expires_days_valid(
    raw: str, expected: int | None, base_env: dict[str, str]
) -> None:
    env = dict(base_env)
    env["WIZARR_EXPIRES_DAYS"] = raw
    assert load_settings(env).wizarr_expires_days == expected


@pytest.mark.parametrize("raw", ["5", "0", "-1", "abc", "7.0"])
def test_wizarr_expires_days_invalid(raw: str, base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["WIZARR_EXPIRES_DAYS"] = raw
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    assert any("WIZARR_EXPIRES_DAYS" in error for error in exc_info.value.errors)


@pytest.mark.parametrize("raw", ["1", "true", "YES", "On", " true "])
def test_bool_true_values(raw: str, base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["SELF_SERVE"] = raw
    assert load_settings(env).self_serve is True


@pytest.mark.parametrize("raw", ["0", "false", "NO", "off", " Off "])
def test_bool_false_values(raw: str, base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["SELF_SERVE"] = raw
    assert load_settings(env).self_serve is False


def test_invalid_bool(base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["AUTO_INVITE"] = "maybe"
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    assert "env AUTO_INVITE must be a boolean, got 'maybe'" in exc_info.value.errors


def test_invalid_optional_int(base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["GUILD_ID"] = "not-an-int"
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    assert any("GUILD_ID must be an integer" in e for e in exc_info.value.errors)


def test_invalid_int_list(base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["ALLOWED_ROLE_IDS"] = "1, nope, 3"
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    assert any("ALLOWED_ROLE_IDS" in e and "'nope'" in e for e in exc_info.value.errors)


def test_invalid_server_ids(base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["WIZARR_SERVER_IDS"] = "abc,def"
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    assert any("WIZARR_SERVER_IDS" in e for e in exc_info.value.errors)


def test_empty_server_ids_list_is_error(base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["WIZARR_SERVER_IDS"] = " , , "
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    assert any(
        "WIZARR_SERVER_IDS must contain at least one integer" in e for e in exc_info.value.errors
    )


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("WIZARR_URL", "not-a-url"),
        ("WIZARR_PUBLIC_URL", "ftp://example.test"),
        ("JELLYFIN_URL", "http://"),
        ("SEERR_URL", "https:///path"),
        ("QUESTORR_URL", "example.test:3000"),
    ],
)
def test_invalid_urls(name: str, raw: str, base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env[name] = raw
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    assert any(name in e and "http(s) URL" in e for e in exc_info.value.errors)


def test_missing_required_collects_everything() -> None:
    with pytest.raises(ConfigError) as exc_info:
        load_settings({})
    errors = exc_info.value.errors
    assert len(errors) == 12
    for name in (
        "DISCORD_TOKEN",
        "WIZARR_URL",
        "WIZARR_PUBLIC_URL",
        "WIZARR_API_KEY",
        "WIZARR_SERVER_IDS",
        "JELLYFIN_URL",
        "JELLYFIN_API_KEY",
        "SEERR_URL",
        "SEERR_API_KEY",
        "QUESTORR_URL",
        "QUESTORR_USERNAME",
        "QUESTORR_PASSWORD",
    ):
        assert f"missing required env: {name}" in errors


def test_aggregates_all_problems(base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["DISCORD_TOKEN"] = ""
    env["GUILD_ID"] = "abc"
    env["AUTO_INVITE"] = "maybe"
    env["ALLOWED_ROLE_IDS"] = "1,x"
    env["JELLYFIN_URL"] = "bad"
    env["WIZARR_EXPIRES_DAYS"] = "5"
    env["POLL_INTERVAL"] = "9"
    env["LOG_LEVEL"] = "VERBOSE"
    env["MAX_DURATION_DAYS"] = "0"
    env["GUESTPASS_EXPIRY_ACTION"] = "keep"
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    joined = "\n".join(exc_info.value.errors)
    assert "missing required env: DISCORD_TOKEN" in joined
    assert "GUILD_ID must be an integer" in joined
    assert "AUTO_INVITE must be a boolean" in joined
    assert "ALLOWED_ROLE_IDS" in joined
    assert "JELLYFIN_URL must be an http(s) URL" in joined
    assert "WIZARR_EXPIRES_DAYS must be 1, 7, 30 or null" in joined
    assert "POLL_INTERVAL must be >= 10" in joined
    assert "LOG_LEVEL must be one of" in joined
    assert "MAX_DURATION_DAYS must be >= 1" in joined
    assert "GUESTPASS_EXPIRY_ACTION must be 'disable' or 'delete'" in joined


def test_secret_values_not_in_error_message(base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["WIZARR_URL"] = "not a url"
    env["QUESTORR_PASSWORD"] = "super-secret-password"
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    message = str(exc_info.value)
    assert "super-secret-password" not in message
    assert exc_info.value.errors


@pytest.mark.parametrize("raw", ["disable", "DISABLE", "delete", " Delete "])
def test_guestpass_expiry_action_valid(raw: str, base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["GUESTPASS_EXPIRY_ACTION"] = raw
    assert load_settings(env).guestpass_expiry_action == raw.strip().lower()


@pytest.mark.parametrize("raw", ["10", "100"])
def test_poll_interval_boundary_valid(raw: str, base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["POLL_INTERVAL"] = raw
    assert load_settings(env).poll_interval == int(raw)


def test_invalid_poll_interval_int(base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["POLL_INTERVAL"] = "soon"
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    assert any("POLL_INTERVAL must be an integer" in e for e in exc_info.value.errors)


def test_invalid_max_duration_days_int(base_env: dict[str, str]) -> None:
    env = dict(base_env)
    env["MAX_DURATION_DAYS"] = "many"
    with pytest.raises(ConfigError) as exc_info:
        load_settings(env)
    assert any("MAX_DURATION_DAYS must be an integer" in e for e in exc_info.value.errors)


def test_config_error_accepts_string() -> None:
    error = ConfigError("boom")
    assert error.errors == ["boom"]
    assert str(error) == "boom"
