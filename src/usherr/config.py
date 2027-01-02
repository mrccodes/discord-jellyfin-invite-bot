"""Environment configuration parsing and validation for usherr."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import aiohttp

from .i18n import translate
from .secrets import SecretKeyError, validate_key

BOOTSTRAP_ENV: tuple[str, ...] = (
    "DATA_DIR",
    "WEB_UI_PORT",
    "USHERR_ENCRYPTION_KEY",
    "LOG_LEVEL",
)

_REQUIRED_ENV: tuple[str, ...] = (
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
)

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})
_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


class ConfigError(ValueError):
    """Aggregate validation error carrying every problem found in the environment."""

    def __init__(self, errors: list[str] | str) -> None:
        if isinstance(errors, str):
            errors = [errors]
        self.errors: list[str] = list(errors)
        super().__init__("\n".join(self.errors))


@dataclass(frozen=True)
class Settings:
    """Typed, validated application settings."""

    discord_token: str = ""
    guild_id: int | None = None
    invites_channel_id: int | None = None
    hide_invite_channel: bool = True
    auto_invite: bool = True
    user_default_discord_role_id: int | None = None
    allowed_role_ids: frozenset[int] = frozenset()
    admin_channel_id: int | None = None
    self_serve: bool = True
    watch_role_ids: frozenset[int] = frozenset()
    wizarr_url: str = ""
    wizarr_public_url: str = ""
    wizarr_api_key: str = ""
    wizarr_server_ids: tuple[int, ...] = ()
    wizarr_library_ids: tuple[int, ...] = ()
    wizarr_expires_days: int | None = 1
    wizarr_duration: str = "unlimited"
    wizarr_allow_downloads: bool = False
    wizarr_allow_live_tv: bool = False
    jellyfin_url: str = ""
    jellyfin_api_key: str = ""
    seerr_url: str = ""
    seerr_api_key: str = ""
    questorr_url: str = ""
    questorr_username: str = ""
    questorr_password: str = ""
    poll_interval: int = 30
    data_dir: Path = Path("/data")
    log_level: str = "INFO"
    max_duration_days: int = 365
    guestpass_expiry_action: str = "disable"
    kick_delete_seerr: bool = True
    webhooks_file: Path = Path("/data/webhooks.yaml")
    onboarding_role_id: int | None = None
    member_role_id: int | None = None
    legacy_hide_channels: tuple[int, ...] = ()
    web_ui_port: int = 8701
    # Two independent admin-configured defaults: Web UI API prose and Discord bot prose.
    default_locale: str = "en"
    discord_locale: str = "en"
    encryption_key: str | None = None
    setting_sources: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Keep the legacy role field and the new onboarding_role_id in sync.
        if self.onboarding_role_id is None and self.user_default_discord_role_id is not None:
            object.__setattr__(self, "onboarding_role_id", self.user_default_discord_role_id)
        elif self.onboarding_role_id is not None:
            object.__setattr__(self, "user_default_discord_role_id", self.onboarding_role_id)

    @property
    def state_path(self) -> Path:
        return self.data_dir / "usherr.db"

    @property
    def legacy_state_path(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def seerr_api_url(self) -> str:
        return f"{self.seerr_url}/api/v1"

    @property
    def http_timeout(self) -> aiohttp.ClientTimeout:
        return aiohttp.ClientTimeout(total=20)

    @property
    def needs_member_intent(self) -> bool:
        """Whether the Discord Server Members Intent is required.

        Blocklist rejoin detection is always available and relies on member join
        events, so member events are always needed (role swaps, auto-invite,
        onboarding default role, blocklist detection and watch-role webhooks all
        depend on them).
        """
        return True


def load_bootstrap_settings(
    env: Mapping[str, str] | None = None, *, locale: str = "en"
) -> Settings:
    """Validate only the bootstrap environment variables needed to boot the Web UI.

    ``locale`` selects catalog messages for bootstrap validation errors (API
    callers pass their resolved request locale); the default stays English for
    CLI callers.
    """
    locale = locale or "en"
    source: Mapping[str, str] = os.environ if env is None else env
    errors: list[str] = []

    def get(name: str) -> str:
        value = source.get(name)
        return value.strip() if isinstance(value, str) else ""

    def port_error(value_repr: str) -> str:
        return translate(
            "api.validation.bootstrap.port",
            locale=locale,
            default="env WEB_UI_PORT must be an integer between 1 and 65535, got {{value}}",
            value=value_repr,
        )

    port_raw = get("WEB_UI_PORT")
    web_ui_port = 8701
    if port_raw:
        try:
            parsed_port = int(port_raw)
        except ValueError:
            errors.append(port_error(repr(port_raw)))
        else:
            if 1 <= parsed_port <= 65535:
                web_ui_port = parsed_port
            else:
                errors.append(port_error(repr(parsed_port)))

    encryption_key: str | None = None
    key_raw = get("USHERR_ENCRYPTION_KEY")
    if key_raw:
        try:
            encryption_key = validate_key(key_raw)
        except SecretKeyError as exc:
            errors.append(
                translate(
                    "api.validation.bootstrap.encryptionKey",
                    locale=locale,
                    default="env USHERR_ENCRYPTION_KEY: {{message}}",
                    message=str(exc),
                )
            )

    data_dir = Path(get("DATA_DIR") or "/data")
    log_level = (get("LOG_LEVEL") or "INFO").upper()
    if log_level not in _LOG_LEVELS:
        errors.append(
            translate(
                "api.validation.bootstrap.logLevel",
                locale=locale,
                default="env LOG_LEVEL must be one of {{levels}}, got {{value}}",
                levels=", ".join(sorted(_LOG_LEVELS)),
                value=repr(log_level),
            )
        )

    if errors:
        raise ConfigError(errors)

    return Settings(
        data_dir=data_dir,
        log_level=log_level,
        web_ui_port=web_ui_port,
        encryption_key=encryption_key,
        webhooks_file=data_dir / "webhooks.yaml",
    )


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Parse and validate all settings, collecting every error into one ConfigError."""
    source: Mapping[str, str] = os.environ if env is None else env
    errors: list[str] = []

    def get(name: str) -> str:
        value = source.get(name)
        return value.strip() if isinstance(value, str) else ""

    missing = {name for name in _REQUIRED_ENV if not get(name)}
    for name in _REQUIRED_ENV:
        if name in missing:
            errors.append(f"missing required env: {name}")

    def parse_optional_int(name: str) -> int | None:
        raw = get(name)
        if not raw:
            return None
        try:
            value = int(raw)
        except ValueError:
            errors.append(f"env {name} must be an integer, got {raw!r}")
            return None
        return value or None

    def parse_int(name: str, default: int) -> int:
        raw = get(name)
        if not raw:
            return default
        try:
            return int(raw)
        except ValueError:
            errors.append(f"env {name} must be an integer, got {raw!r}")
            return default

    def parse_bool(name: str, default: bool) -> bool:
        raw = get(name).lower()
        if not raw:
            return default
        if raw in _TRUE_VALUES:
            return True
        if raw in _FALSE_VALUES:
            return False
        errors.append(f"env {name} must be a boolean, got {raw!r}")
        return default

    def parse_int_list(name: str) -> list[int]:
        raw = get(name)
        out: list[int] = []
        if not raw:
            return out
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                out.append(int(part))
            except ValueError:
                errors.append(f"env {name} must be comma-separated integers, got {part!r}")
        return out

    def parse_url(name: str) -> str:
        raw = get(name)
        if not raw:
            return ""
        parsed = urlparse(raw)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            errors.append(f"env {name} must be an http(s) URL, got {raw!r}")
        return raw.rstrip("/")

    discord_token = get("DISCORD_TOKEN")
    guild_id = parse_optional_int("GUILD_ID")
    invites_channel_id = parse_optional_int("INVITES_CHANNEL_ID")
    hide_invite_channel = parse_bool("HIDE_INVITE_CHANNEL", True)
    legacy_hide_channels = (
        (invites_channel_id,) if hide_invite_channel and invites_channel_id is not None else ()
    )
    auto_invite = parse_bool("AUTO_INVITE", True)
    onboarding_role_id = parse_optional_int("USER_DEFAULT_DISCORD_ROLE_ID")
    member_role_id = parse_optional_int("MEMBER_ROLE_ID")
    allowed_role_ids = frozenset(parse_int_list("ALLOWED_ROLE_IDS"))
    admin_channel_id = parse_optional_int("ADMIN_CHANNEL_ID")

    wizarr_url = parse_url("WIZARR_URL")
    wizarr_public_url = parse_url("WIZARR_PUBLIC_URL")
    wizarr_api_key = get("WIZARR_API_KEY")
    wizarr_server_ids = tuple(parse_int_list("WIZARR_SERVER_IDS"))
    wizarr_library_ids = tuple(parse_int_list("WIZARR_LIBRARY_IDS"))
    if (
        "WIZARR_SERVER_IDS" not in missing
        and not wizarr_server_ids
        and not any(err.startswith("env WIZARR_SERVER_IDS") for err in errors)
    ):
        errors.append("env WIZARR_SERVER_IDS must contain at least one integer")

    expires_raw = get("WIZARR_EXPIRES_DAYS")
    wizarr_expires_days: int | None
    if not expires_raw:
        wizarr_expires_days = 1
    elif expires_raw.lower() in ("null", "none"):
        wizarr_expires_days = None
    else:
        try:
            expires_value: int | None = int(expires_raw)
        except ValueError:
            errors.append("env WIZARR_EXPIRES_DAYS must be 1, 7, 30 or null")
            expires_value = 1
        else:
            if expires_value not in (1, 7, 30):
                errors.append("env WIZARR_EXPIRES_DAYS must be 1, 7, 30 or null")
        wizarr_expires_days = expires_value

    wizarr_duration = get("WIZARR_DURATION") or "unlimited"
    wizarr_allow_downloads = parse_bool("WIZARR_ALLOW_DOWNLOADS", False)
    wizarr_allow_live_tv = parse_bool("WIZARR_ALLOW_LIVE_TV", False)

    jellyfin_url = parse_url("JELLYFIN_URL")
    jellyfin_api_key = get("JELLYFIN_API_KEY")
    seerr_url = parse_url("SEERR_URL")
    seerr_api_key = get("SEERR_API_KEY")
    questorr_url = parse_url("QUESTORR_URL")
    questorr_username = get("QUESTORR_USERNAME")
    questorr_password = get("QUESTORR_PASSWORD")

    poll_interval = parse_int("POLL_INTERVAL", 30)
    if poll_interval < 10:
        errors.append(f"env POLL_INTERVAL must be >= 10, got {poll_interval}")

    data_dir_raw = get("DATA_DIR") or "/data"
    data_dir = Path(data_dir_raw)

    log_level = (get("LOG_LEVEL") or "INFO").upper()
    if log_level not in _LOG_LEVELS:
        errors.append(
            f"env LOG_LEVEL must be one of {', '.join(sorted(_LOG_LEVELS))}, got {log_level!r}"
        )

    web_ui_port = parse_int("WEB_UI_PORT", 8701)
    if not 1 <= web_ui_port <= 65535:
        errors.append(
            f"env WEB_UI_PORT must be an integer between 1 and 65535, got {web_ui_port!r}"
        )

    encryption_key: str | None = None
    key_raw = get("USHERR_ENCRYPTION_KEY")
    if key_raw:
        try:
            encryption_key = validate_key(key_raw)
        except SecretKeyError as exc:
            errors.append(f"env USHERR_ENCRYPTION_KEY: {exc}")

    webhooks_file = data_dir / "webhooks.yaml"

    if errors:
        raise ConfigError(errors)

    return Settings(
        discord_token=discord_token,
        guild_id=guild_id,
        invites_channel_id=invites_channel_id,
        hide_invite_channel=hide_invite_channel,
        auto_invite=auto_invite,
        user_default_discord_role_id=onboarding_role_id,
        onboarding_role_id=onboarding_role_id,
        member_role_id=member_role_id,
        allowed_role_ids=allowed_role_ids,
        admin_channel_id=admin_channel_id,
        wizarr_url=wizarr_url,
        wizarr_public_url=wizarr_public_url,
        wizarr_api_key=wizarr_api_key,
        wizarr_server_ids=wizarr_server_ids,
        wizarr_library_ids=wizarr_library_ids,
        wizarr_expires_days=wizarr_expires_days,
        wizarr_duration=wizarr_duration,
        wizarr_allow_downloads=wizarr_allow_downloads,
        wizarr_allow_live_tv=wizarr_allow_live_tv,
        jellyfin_url=jellyfin_url,
        jellyfin_api_key=jellyfin_api_key,
        seerr_url=seerr_url,
        seerr_api_key=seerr_api_key,
        questorr_url=questorr_url,
        questorr_username=questorr_username,
        questorr_password=questorr_password,
        poll_interval=poll_interval,
        data_dir=data_dir,
        log_level=log_level,
        webhooks_file=webhooks_file,
        legacy_hide_channels=legacy_hide_channels,
        web_ui_port=web_ui_port,
        encryption_key=encryption_key,
    )
