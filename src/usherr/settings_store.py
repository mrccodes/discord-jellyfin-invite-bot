"""Database-backed configuration store with env seeding, validation and secret sealing."""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlparse

from .clients.webhooks import (
    is_sensitive_header,
    looks_like_ciphertext,
    seal_header_value,
)
from .config import ConfigError, Settings, load_bootstrap_settings
from .i18n import available_locales, translate
from .secrets import SecretKeyError, SecretStore
from .state import Repository

log = logging.getLogger("usherr.settings_store")

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})
_URL_KEYS = frozenset(
    {"wizarr.url", "wizarr.public_url", "jellyfin.url", "seerr.url", "questorr.url"}
)
_BOOTSTRAP_ONLY_KEYS = frozenset({"security.encryption_key"})
_READONLY_KEYS = frozenset({"webui.port", "security.encryption_key"})
_LOCALE_KEYS = frozenset({"webui.default_locale", "discord.locale"})
_ENV_REF_FULL_RE = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$")
_HEADER_ENCRYPTED_KEY = "__encrypted__"

INTERNAL_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "webui.session_secret",
        "webui.passcode_hash",
        "webui.setup_complete",
        "webui.setup_draft",
        "webui.auth_sessions",
    }
)

# key -> (kind, default, group)
SETTING_KEYS: dict[str, tuple[str, Any, str]] = {
    "discord.token": ("secret", "", "discord"),
    "discord.guild_id": ("int", None, "discord"),
    "discord.invites_channel_id": ("int", None, "discord"),
    "discord.admin_channel_id": ("int", None, "discord"),
    "discord.onboarding_role_id": ("int", None, "discord"),
    "discord.member_role_id": ("int", None, "discord"),
    "discord.locale": ("str", "en", "discord"),
    "roles.allowed_role_ids": ("int_list", (), "roles"),
    "roles.watch_role_ids": ("int_list", (), "roles"),
    "onboarding.auto_invite": ("bool", True, "onboarding"),
    "onboarding.self_serve": ("bool", True, "onboarding"),
    "wizarr.url": ("str", "", "wizarr"),
    "wizarr.public_url": ("str", "", "wizarr"),
    "wizarr.api_key": ("secret", "", "wizarr"),
    "wizarr.server_ids": ("int_list", (), "wizarr"),
    "wizarr.library_ids": ("int_list", (), "wizarr"),
    "wizarr.expires_days": ("int", 1, "wizarr"),
    "wizarr.duration": ("str", "unlimited", "wizarr"),
    "wizarr.allow_downloads": ("bool", False, "wizarr"),
    "wizarr.allow_live_tv": ("bool", False, "wizarr"),
    "jellyfin.url": ("str", "", "jellyfin"),
    "jellyfin.api_key": ("secret", "", "jellyfin"),
    "seerr.url": ("str", "", "seerr"),
    "seerr.api_key": ("secret", "", "seerr"),
    "questorr.url": ("str", "", "questorr"),
    "questorr.username": ("str", "", "questorr"),
    "questorr.password": ("secret", "", "questorr"),
    "lifecycle.poll_interval": ("int", 30, "lifecycle"),
    "lifecycle.max_duration_days": ("int", 365, "lifecycle"),
    "lifecycle.guestpass_expiry_action": ("str", "disable", "lifecycle"),
    "lifecycle.kick_delete_seerr": ("bool", True, "lifecycle"),
    "webui.port": ("int", 8701, "webui"),
    "webui.default_locale": ("str", "en", "webui"),
    "security.encryption_key": ("secret", None, "webui"),
    "legacy.hide_channels_after_onboarding": ("int_list", (), "legacy"),
}

SECRET_KEYS: frozenset[str] = frozenset(
    {
        "discord.token",
        "wizarr.api_key",
        "jellyfin.api_key",
        "seerr.api_key",
        "questorr.password",
    }
)

ENV_TO_KEY: dict[str, str] = {
    "DISCORD_TOKEN": "discord.token",
    "GUILD_ID": "discord.guild_id",
    "INVITES_CHANNEL_ID": "discord.invites_channel_id",
    "AUTO_INVITE": "onboarding.auto_invite",
    "USER_DEFAULT_DISCORD_ROLE_ID": "discord.onboarding_role_id",
    "MEMBER_ROLE_ID": "discord.member_role_id",
    "ALLOWED_ROLE_IDS": "roles.allowed_role_ids",
    "ADMIN_CHANNEL_ID": "discord.admin_channel_id",
    "WIZARR_URL": "wizarr.url",
    "WIZARR_PUBLIC_URL": "wizarr.public_url",
    "WIZARR_API_KEY": "wizarr.api_key",
    "WIZARR_SERVER_IDS": "wizarr.server_ids",
    "WIZARR_LIBRARY_IDS": "wizarr.library_ids",
    "WIZARR_EXPIRES_DAYS": "wizarr.expires_days",
    "WIZARR_DURATION": "wizarr.duration",
    "WIZARR_ALLOW_DOWNLOADS": "wizarr.allow_downloads",
    "WIZARR_ALLOW_LIVE_TV": "wizarr.allow_live_tv",
    "JELLYFIN_URL": "jellyfin.url",
    "JELLYFIN_API_KEY": "jellyfin.api_key",
    "SEERR_URL": "seerr.url",
    "SEERR_API_KEY": "seerr.api_key",
    "QUESTORR_URL": "questorr.url",
    "QUESTORR_USERNAME": "questorr.username",
    "QUESTORR_PASSWORD": "questorr.password",
    "POLL_INTERVAL": "lifecycle.poll_interval",
    "WEB_UI_PORT": "webui.port",
    "HIDE_INVITE_CHANNEL": "legacy.hide_channels_after_onboarding",
}

_KEY_TO_ENV: dict[str, str] = {}
for _env_name, _key in ENV_TO_KEY.items():
    _KEY_TO_ENV.setdefault(_key, _env_name)

REQUIRED_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "discord.token",
        "wizarr.url",
        "wizarr.public_url",
        "wizarr.api_key",
        "wizarr.server_ids",
        "jellyfin.url",
        "jellyfin.api_key",
        "seerr.url",
        "seerr.api_key",
        "questorr.url",
        "questorr.username",
        "questorr.password",
    }
)

SETTING_META: dict[str, dict[str, Any]] = {
    "discord.token": {
        "label": "Discord Bot Token",
        "help": "Bot token from the Discord Developer Portal.",
    },
    "discord.guild_id": {"label": "Guild ID", "help": "Discord server ID to operate in."},
    "discord.invites_channel_id": {
        "label": "Invites Channel ID",
        "help": "Channel where self-serve /invite is allowed.",
    },
    "discord.admin_channel_id": {
        "label": "Admin Channel ID",
        "help": "Channel for admin notifications.",
    },
    "discord.onboarding_role_id": {
        "label": "Onboarding Role",
        "help": "Role given on join while onboarding.",
    },
    "discord.member_role_id": {
        "label": "Member Role",
        "help": "Role granted after onboarding completes.",
    },
    "discord.locale": {
        "label": "Discord Bot Language",
        "help": (
            "Default language for Discord bot replies, direct messages and admin notices "
            "(e.g. en, de-DE). Independent of the Web UI language."
        ),
    },
    "roles.allowed_role_ids": {
        "label": "Allowed Role IDs",
        "help": "Roles allowed to use self-serve /invite.",
    },
    "roles.watch_role_ids": {
        "label": "Watched Role IDs",
        "help": "Roles whose removal fires member.role_lost.",
    },
    "onboarding.auto_invite": {
        "label": "Auto-invite New Members",
        "help": "Automatically DM invites to new members.",
    },
    "onboarding.self_serve": {
        "label": "Self-serve Invites",
        "help": "Allow members to run /invite themselves.",
    },
    "wizarr.url": {"label": "Wizarr URL", "help": "Internal Wizarr base URL."},
    "wizarr.public_url": {
        "label": "Wizarr Public URL",
        "help": "Public base URL used in invite links.",
    },
    "wizarr.api_key": {"label": "Wizarr API Key", "help": "Wizarr API key."},
    "wizarr.server_ids": {
        "label": "Wizarr Server IDs",
        "help": "Media server IDs to attach to invitations.",
    },
    "wizarr.library_ids": {
        "label": "Wizarr Library IDs",
        "help": "Optional library IDs to attach.",
    },
    "wizarr.expires_days": {
        "label": "Invite Link Expiry (days)",
        "help": "1, 7, 30 or null/unlimited.",
    },
    "wizarr.duration": {"label": "Wizarr Duration", "help": "Account duration: unlimited or days."},
    "wizarr.allow_downloads": {
        "label": "Allow Downloads",
        "help": "Let invited users download media.",
    },
    "wizarr.allow_live_tv": {"label": "Allow Live TV", "help": "Let invited users access Live TV."},
    "jellyfin.url": {"label": "Jellyfin URL", "help": "Internal Jellyfin base URL."},
    "jellyfin.api_key": {"label": "Jellyfin API Key", "help": "Jellyfin admin API key."},
    "seerr.url": {"label": "Seerr URL", "help": "Internal Seerr base URL."},
    "seerr.api_key": {"label": "Seerr API Key", "help": "Seerr admin API key."},
    "questorr.url": {"label": "Questorr URL", "help": "Internal Questorr dashboard URL."},
    "questorr.username": {
        "label": "Questorr Username",
        "help": "Questorr dashboard admin username.",
    },
    "questorr.password": {
        "label": "Questorr Password",
        "help": "Questorr dashboard admin password.",
    },
    "lifecycle.poll_interval": {
        "label": "Poll Interval (seconds)",
        "help": "Seconds between polls and maintenance sweeps.",
    },
    "lifecycle.max_duration_days": {
        "label": "Max Duration (days)",
        "help": "Upper bound for suspend/guestpass durations.",
    },
    "lifecycle.guestpass_expiry_action": {
        "label": "Guestpass Expiry Action",
        "help": "disable or delete.",
    },
    "lifecycle.kick_delete_seerr": {
        "label": "Kick Deletes Seerr User",
        "help": "Delete Seerr user on /kick.",
    },
    "webui.port": {"label": "Web UI Port", "help": "Bootstrap port for the Web UI (WEB_UI_PORT)."},
    "webui.default_locale": {
        "label": "Default Web UI Language",
        "help": (
            "Default language for Web UI API text such as setting labels, setup checks and "
            "error messages (e.g. en, de-DE). The dashboard language selector overrides it; "
            "independent of the Discord bot language."
        ),
    },
    "security.encryption_key": {
        "label": "Encryption Key",
        "help": "Bootstrap USHERR_ENCRYPTION_KEY (never stored in DB).",
    },
    "legacy.hide_channels_after_onboarding": {
        "label": "Legacy Channel Hiding",
        "help": "Deprecated compatibility setting for channel overwrites.",
    },
}


def _meta(key: str, locale: str = "en") -> dict[str, Any]:
    info = SETTING_META.get(key, {"label": key, "help": ""})
    locale = locale or "en"
    label = translate(
        f"api.settings.{key}.label",
        locale=locale,
        default=str(info.get("label", key)),
    )
    help_text = translate(
        f"api.settings.{key}.help",
        locale=locale,
        default=str(info.get("help", "")),
    )
    return {
        "label": label,
        "help": help_text,
        "required": key in REQUIRED_SETTING_KEYS,
    }


def _default_for(key: str) -> Any:
    return SETTING_KEYS[key][1]


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, (list, tuple, set, frozenset)):
        return len(value) == 0
    return False


def _coerce_typed(key: str, value: Any, locale: str = "en") -> Any:
    locale = locale or "en"
    kind = SETTING_KEYS[key][0]
    default = _default_for(key)
    if kind == "secret":
        if value is None:
            return ""
        return str(value).strip()
    if kind == "str":
        if value is None:
            return ""
        text = str(value).strip()
        if key in _URL_KEYS:
            text = text.rstrip("/")
        return text
    if kind == "int":
        if value is None:
            if key == "wizarr.expires_days":
                return None
            return default
        if isinstance(value, str) and not value.strip():
            return default
        if isinstance(value, bool):
            raise ValueError(
                translate("api.validation.integer", locale=locale, default="must be an integer")
            )
        if isinstance(value, int):
            parsed = value
        elif isinstance(value, float):
            raise ValueError(
                translate("api.validation.integer", locale=locale, default="must be an integer")
            )
        else:
            raw = str(value).strip()
            if key == "wizarr.expires_days" and raw.lower() in ("null", "none"):
                return None
            try:
                parsed = int(raw)
            except ValueError as exc:
                raise ValueError(
                    translate(
                        "api.validation.integerGot",
                        locale=locale,
                        default="must be an integer, got {{value}}",
                        value=repr(raw),
                    )
                ) from exc
        if key == "wizarr.expires_days":
            return parsed
        if default is None and parsed == 0:
            return None
        return parsed
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            if value in (0, 1):
                return bool(value)
            raise ValueError(
                translate("api.validation.boolean", locale=locale, default="must be a boolean")
            )
        if value is None or (isinstance(value, str) and not value.strip()):
            return default
        raw = str(value).strip().lower()
        if raw in _TRUE_VALUES:
            return True
        if raw in _FALSE_VALUES:
            return False
        raise ValueError(
            translate(
                "api.validation.booleanGot",
                locale=locale,
                default="must be a boolean, got {{value}}",
                value=repr(raw),
            )
        )
    if kind in ("int_list", "str_list"):
        if value is None or (isinstance(value, str) and not value.strip()):
            return ()
        if isinstance(value, str):
            parts: list[Any] = [part.strip() for part in value.split(",") if part.strip()]
        elif isinstance(value, (list, tuple, set, frozenset)):
            parts = list(value)
        else:
            raise ValueError(
                translate(
                    "api.validation.listKind",
                    locale=locale,
                    default="must be a {{kind}}",
                    kind=kind,
                )
            )
        out: list[Any] = []
        for part in parts:
            if kind == "int_list":
                if isinstance(part, bool):
                    raise ValueError(
                        translate(
                            "api.validation.integers",
                            locale=locale,
                            default="must be integers",
                        )
                    )
                try:
                    out.append(int(part))
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        translate(
                            "api.validation.integerListGot",
                            locale=locale,
                            default="must be comma-separated integers, got {{value}}",
                            value=repr(part),
                        )
                    ) from exc
            else:
                out.append(str(part))
        return tuple(out)
    raise ValueError(
        translate(
            "api.validation.unknownType",
            locale=locale,
            default="unknown setting type {{kind}}",
            kind=repr(kind),
        )
    )


def _validate_typed(key: str, value: Any, locale: str = "en") -> list[str]:
    locale = locale or "en"
    errors: list[str] = []
    env_name = _KEY_TO_ENV.get(key)
    env_suffix = f" ({env_name})" if env_name else ""
    if key in REQUIRED_SETTING_KEYS and _is_empty(value):
        errors.append(
            translate(
                "api.validation.requiredMissing",
                locale=locale,
                default="missing required setting '{{setting}}'{{env}}",
                setting=key,
                env=env_suffix,
            )
        )
    if key in _URL_KEYS and not _is_empty(value):
        parsed = urlparse(str(value))
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            errors.append(
                translate(
                    "api.validation.url",
                    locale=locale,
                    default="setting '{{setting}}'{{env}} must be an http(s) URL",
                    setting=key,
                    env=env_suffix,
                )
            )
    if key == "wizarr.expires_days" and value is not None and value not in (1, 7, 30):
        errors.append(
            translate(
                "api.validation.expiresDays",
                locale=locale,
                default="setting '{{setting}}' must be 1, 7, 30 or null",
                setting=key,
            )
        )
    if key == "wizarr.duration" and _is_empty(value):
        errors.append(
            translate(
                "api.validation.durationNotEmpty",
                locale=locale,
                default="setting '{{setting}}' must not be empty",
                setting=key,
            )
        )
    if key == "lifecycle.poll_interval" and isinstance(value, int) and value < 10:
        errors.append(
            translate(
                "api.validation.minValue",
                locale=locale,
                default="setting '{{setting}}' must be >= {{min}}, got {{value}}",
                setting=key,
                min=10,
                value=value,
            )
        )
    if key == "lifecycle.max_duration_days" and isinstance(value, int) and value < 1:
        errors.append(
            translate(
                "api.validation.minValue",
                locale=locale,
                default="setting '{{setting}}' must be >= {{min}}, got {{value}}",
                setting=key,
                min=1,
                value=value,
            )
        )
    if key == "lifecycle.guestpass_expiry_action" and value not in ("disable", "delete"):
        errors.append(
            translate(
                "api.validation.guestpassExpiryAction",
                locale=locale,
                default="setting '{{setting}}' must be 'disable' or 'delete'",
                setting=key,
            )
        )
    if key == "webui.port" and isinstance(value, int) and not 1 <= value <= 65535:
        errors.append(
            translate(
                "api.validation.portRange",
                locale=locale,
                default="setting '{{setting}}' must be between 1 and 65535, got {{value}}",
                setting=key,
                value=value,
            )
        )
    if key in _LOCALE_KEYS:
        shipped = available_locales()
        if value not in shipped:
            errors.append(
                translate(
                    "api.validation.locale",
                    locale=locale,
                    default="setting '{{setting}}' must be one of: {{locales}}",
                    setting=key,
                    locales=", ".join(shipped),
                )
            )
    return errors


def _seed_env_messages(env_name: str, key: str, raw: str, locale: str) -> list[str]:
    """Coerce and validate one env-seeded value, returning localized error messages."""
    locale = locale or "en"
    try:
        typed = _coerce_typed(key, raw, locale=locale)
    except ValueError as exc:
        return [
            translate(
                "api.validation.envCoerce",
                locale=locale,
                default="env {{env}}: setting '{{setting}}' {{message}}",
                env=env_name,
                setting=key,
                message=str(exc),
            )
        ]
    value_errors = _validate_typed(key, typed, locale=locale)
    return [
        translate(
            "api.validation.envValidation",
            locale=locale,
            default="env {{env}}: {{error}}",
            env=env_name,
            error=error,
        )
        for error in value_errors
    ]


class ConfigStore:
    """Single source of truth for DB-backed settings."""

    def __init__(
        self,
        repo: Repository,
        secrets: SecretStore,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.repo = repo
        self.secrets = secrets
        self.env: Mapping[str, str] = os.environ if env is None else env
        self._bootstrap = Settings()
        self._bootstrap_errors: list[str] = []
        self._load_bootstrap()
        self._rows: Mapping[str, dict[str, Any]] = {}
        self._env_seeded: list[str] = []
        self._legacy_hide_compat = False
        self._seed_errors: dict[str, list[str]] = {}
        self._webhook_rows_cache: list[dict[str, Any]] = []

    def _load_bootstrap(self, locale: str = "en") -> None:
        try:
            self._bootstrap = load_bootstrap_settings(self.env, locale=locale or "en")
            self._bootstrap_errors = []
        except ConfigError as exc:
            self._bootstrap = load_bootstrap_settings({})
            self._bootstrap_errors = list(exc.errors)

    def _localized_bootstrap_errors(self, locale: str) -> list[str]:
        if not self._bootstrap_errors or locale == "en":
            return list(self._bootstrap_errors)
        try:
            load_bootstrap_settings(self.env, locale=locale)
        except ConfigError as exc:
            return list(exc.errors)
        except Exception:
            pass
        return list(self._bootstrap_errors)

    def _env_value(self, name: str) -> str:
        value = self.env.get(name)
        return value.strip() if isinstance(value, str) else ""

    def _serialize_for_db(self, key: str, typed_value: Any) -> tuple[str, int]:
        if key in SECRET_KEYS:
            sealed, encrypted = self.secrets.seal(
                typed_value if isinstance(typed_value, str) else None
            )
            if encrypted:
                assert sealed is not None
                return sealed, 1
            return json.dumps(sealed if sealed is not None else ""), 0
        return json.dumps(
            typed_value if not isinstance(typed_value, tuple) else list(typed_value)
        ), 0

    def _decode_row(
        self,
        key: str,
        row: Mapping[str, Any],
        errors: list[str],
        locale: str = "en",
    ) -> Any:
        locale = locale or "en"
        default = _default_for(key)
        value_text = row.get("value")
        encrypted = bool(row.get("encrypted"))
        if encrypted:
            try:
                plain: Any = self.secrets.unseal(
                    value_text if isinstance(value_text, str) else None, 1
                )
            except SecretKeyError as exc:
                errors.append(
                    translate(
                        "api.validation.setting",
                        locale=locale,
                        default="setting '{{setting}}': {{message}}",
                        setting=key,
                        message=str(exc),
                    )
                )
                return default
        else:
            if value_text is None:
                plain = None
            elif isinstance(value_text, str):
                try:
                    plain = json.loads(value_text)
                except (ValueError, TypeError):
                    plain = value_text
            else:
                plain = value_text
        try:
            return _coerce_typed(key, plain, locale=locale)
        except ValueError as exc:
            errors.append(
                translate(
                    "api.validation.setting",
                    locale=locale,
                    default="setting '{{setting}}': {{message}}",
                    setting=key,
                    message=str(exc),
                )
            )
            return default

    def _construct(
        self,
        rows: Mapping[str, Mapping[str, Any]],
        locale: str = "en",
    ) -> tuple[Settings, list[str]]:
        locale = locale or "en"
        errors: list[str] = []
        values: dict[str, Any] = {}
        for key, (_kind, default, _group) in SETTING_KEYS.items():
            row = rows.get(key)
            if row is None:
                values[key] = default
            else:
                values[key] = self._decode_row(key, row, errors, locale=locale)
        # Bootstrap environment always supplies these two values.
        values["webui.port"] = self._bootstrap.web_ui_port
        values["security.encryption_key"] = self._bootstrap.encryption_key
        for key, value in values.items():
            errors.extend(_validate_typed(key, value, locale=locale))

        sources: dict[str, str] = {}
        for key in SETTING_KEYS:
            row = rows.get(key)
            if row is not None:
                sources[key] = str(row.get("source") or "default")
            elif key == "security.encryption_key":
                sources[key] = "env" if self._bootstrap.encryption_key else "default"
            elif key == "webui.port":
                sources[key] = "env" if self._env_value("WEB_UI_PORT") else "default"
            else:
                sources[key] = "default"

        legacy_channels = tuple(values["legacy.hide_channels_after_onboarding"] or ())
        settings = Settings(
            discord_token=str(values["discord.token"]),
            guild_id=values["discord.guild_id"],
            invites_channel_id=values["discord.invites_channel_id"],
            hide_invite_channel=bool(legacy_channels),
            auto_invite=bool(values["onboarding.auto_invite"]),
            user_default_discord_role_id=values["discord.onboarding_role_id"],
            onboarding_role_id=values["discord.onboarding_role_id"],
            member_role_id=values["discord.member_role_id"],
            allowed_role_ids=frozenset(values["roles.allowed_role_ids"]),
            admin_channel_id=values["discord.admin_channel_id"],
            self_serve=bool(values["onboarding.self_serve"]),
            watch_role_ids=frozenset(values["roles.watch_role_ids"]),
            wizarr_url=str(values["wizarr.url"]),
            wizarr_public_url=str(values["wizarr.public_url"]),
            wizarr_api_key=str(values["wizarr.api_key"]),
            wizarr_server_ids=tuple(values["wizarr.server_ids"]),
            wizarr_library_ids=tuple(values["wizarr.library_ids"]),
            wizarr_expires_days=values["wizarr.expires_days"],
            wizarr_duration=str(values["wizarr.duration"]),
            wizarr_allow_downloads=bool(values["wizarr.allow_downloads"]),
            wizarr_allow_live_tv=bool(values["wizarr.allow_live_tv"]),
            jellyfin_url=str(values["jellyfin.url"]),
            jellyfin_api_key=str(values["jellyfin.api_key"]),
            seerr_url=str(values["seerr.url"]),
            seerr_api_key=str(values["seerr.api_key"]),
            questorr_url=str(values["questorr.url"]),
            questorr_username=str(values["questorr.username"]),
            questorr_password=str(values["questorr.password"]),
            poll_interval=int(values["lifecycle.poll_interval"]),
            data_dir=self._bootstrap.data_dir,
            log_level=self._bootstrap.log_level,
            max_duration_days=int(values["lifecycle.max_duration_days"]),
            guestpass_expiry_action=str(values["lifecycle.guestpass_expiry_action"]),
            kick_delete_seerr=bool(values["lifecycle.kick_delete_seerr"]),
            webhooks_file=self._bootstrap.data_dir / "webhooks.yaml",
            legacy_hide_channels=legacy_channels,
            web_ui_port=self._bootstrap.web_ui_port,
            default_locale=str(values["webui.default_locale"]),
            discord_locale=str(values["discord.locale"]),
            encryption_key=self._bootstrap.encryption_key,
            setting_sources=sources,
        )
        return settings, errors

    def _legacy_hide_active(self, rows: Mapping[str, Mapping[str, Any]]) -> bool:
        row = rows.get("legacy.hide_channels_after_onboarding")
        if row is None:
            return False
        try:
            value = json.loads(str(row.get("value") or "[]"))
        except (ValueError, TypeError):
            return False
        return bool(value)

    async def initialize(self, locale: str = "en") -> Settings:
        locale = locale or "en"
        errors = self._localized_bootstrap_errors(locale)
        seed_errors: dict[str, list[str]] = {}
        existing = await self.repo.get_settings_map()
        entries: list[dict[str, Any]] = []
        seeded_env: list[str] = []
        for env_name, key in ENV_TO_KEY.items():
            if key == "legacy.hide_channels_after_onboarding":
                continue
            if key in _BOOTSTRAP_ONLY_KEYS:
                continue
            raw = self._env_value(env_name)
            if not raw or key in existing:
                continue
            messages = _seed_env_messages(env_name, key, raw, locale)
            if messages:
                errors.extend(messages)
                seed_errors.setdefault(key, []).extend(messages)
                continue
            typed = _coerce_typed(key, raw, locale=locale)
            text, encrypted = self._serialize_for_db(key, typed)
            entries.append(
                {
                    "key": key,
                    "value": text,
                    "encrypted": encrypted,
                    "source": "env",
                }
            )
            seeded_env.append(env_name)

        if "legacy.hide_channels_after_onboarding" not in existing:
            hide_raw = self._env_value("HIDE_INVITE_CHANNEL").lower()
            invites_raw = self._env_value("INVITES_CHANNEL_ID")
            if (not hide_raw or hide_raw in _TRUE_VALUES) and invites_raw:
                try:
                    channel_id = int(invites_raw)
                except ValueError:
                    channel_id = None
                if channel_id is not None:
                    text, encrypted = self._serialize_for_db(
                        "legacy.hide_channels_after_onboarding", (channel_id,)
                    )
                    entries.append(
                        {
                            "key": "legacy.hide_channels_after_onboarding",
                            "value": text,
                            "encrypted": encrypted,
                            "source": "env",
                        }
                    )
                    if hide_raw and "HIDE_INVITE_CHANNEL" not in seeded_env:
                        seeded_env.append("HIDE_INVITE_CHANNEL")

        if entries:
            await self.repo.set_settings_bulk(entries)
        rows = await self.repo.get_settings_map()
        self._rows = rows
        self._env_seeded = seeded_env
        self._legacy_hide_compat = self._legacy_hide_active(rows)
        self._webhook_rows_cache = await self.repo.list_webhooks()
        settings, construct_errors = self._construct(rows, locale=locale)
        all_errors = [*errors, *construct_errors]
        self._seed_errors = seed_errors
        if all_errors:
            raise ConfigError(all_errors)
        return settings

    def build_settings(
        self,
        db_rows: Mapping[str, dict] | None = None,
        locale: str = "en",
    ) -> Settings:
        rows = self._rows if db_rows is None else db_rows
        settings, _errors = self._construct(rows, locale=locale)
        return settings

    async def get_settings(self) -> Settings:
        rows = await self.repo.get_settings_map()
        self._rows = rows
        self._legacy_hide_compat = self._legacy_hide_active(rows)
        return self.build_settings(rows)

    def _validate_key(self, key: str, locale: str = "en") -> None:
        locale = locale or "en"
        if key not in SETTING_KEYS:
            raise ValueError(
                translate(
                    "api.http.unknownSettingKey",
                    locale=locale,
                    default="unknown setting key: {{setting}}",
                    setting=key,
                )
            )
        if key in _BOOTSTRAP_ONLY_KEYS:
            raise ValueError(
                translate(
                    "api.http.bootstrapOnlySetting",
                    locale=locale,
                    default="setting '{{setting}}' is bootstrap-only and cannot be stored",
                    setting=key,
                )
            )

    def _effective_source(
        self,
        key: str,
        typed: Any,
        requested_source: str,
        existing_row: Mapping[str, Any] | None,
    ) -> str:
        """Keep ``env`` provenance for seeded values echoed unchanged by the UI."""
        if (
            existing_row is not None
            and str(existing_row.get("source") or "") == "env"
            and requested_source == "ui"
        ):
            decode_errors: list[str] = []
            current = self._decode_row(key, existing_row, decode_errors)
            if not decode_errors and current == typed:
                return "env"
        return requested_source

    async def set_value(
        self, key: str, value: Any, *, source: str = "ui", locale: str = "en"
    ) -> Settings:
        locale = locale or "en"
        self._validate_key(key, locale=locale)
        try:
            typed = _coerce_typed(key, value, locale=locale)
        except ValueError as exc:
            raise ConfigError(
                [
                    translate(
                        "api.validation.setting",
                        locale=locale,
                        default="setting '{{setting}}': {{message}}",
                        setting=key,
                        message=str(exc),
                    )
                ]
            ) from exc
        errors = _validate_typed(key, typed, locale=locale)
        if errors:
            raise ConfigError(errors)
        existing_row = await self.repo.get_setting(key)
        effective_source = self._effective_source(key, typed, source, existing_row)
        text, encrypted = self._serialize_for_db(key, typed)
        await self.repo.set_setting(key, text, encrypted=encrypted, source=effective_source)
        self._seed_errors.pop(key, None)
        rows = await self.repo.get_settings_map()
        self._rows = rows
        self._legacy_hide_compat = self._legacy_hide_active(rows)
        return self.build_settings(rows, locale=locale)

    async def set_values(
        self, values: dict[str, Any], *, source: str = "ui", locale: str = "en"
    ) -> Settings:
        locale = locale or "en"
        entries: list[dict[str, Any]] = []
        errors: list[str] = []
        existing_rows = await self.repo.get_settings_map() if values else {}
        for key, value in values.items():
            try:
                self._validate_key(key, locale=locale)
                typed = _coerce_typed(key, value, locale=locale)
            except ValueError as exc:
                errors.append(
                    translate(
                        "api.validation.setting",
                        locale=locale,
                        default="setting '{{setting}}': {{message}}",
                        setting=key,
                        message=str(exc),
                    )
                )
                continue
            key_errors = _validate_typed(key, typed, locale=locale)
            if key_errors:
                errors.extend(key_errors)
                continue
            effective_source = self._effective_source(key, typed, source, existing_rows.get(key))
            text, encrypted = self._serialize_for_db(key, typed)
            entries.append(
                {
                    "key": key,
                    "value": text,
                    "encrypted": encrypted,
                    "source": effective_source,
                }
            )
        if errors:
            raise ConfigError(errors)
        if entries:
            await self.repo.set_settings_bulk(entries)
            for entry in entries:
                self._seed_errors.pop(entry["key"], None)
        rows = await self.repo.get_settings_map()
        self._rows = rows
        self._legacy_hide_compat = self._legacy_hide_active(rows)
        return self.build_settings(rows, locale=locale)

    async def reveal_secret(self, key: str) -> str | None:
        if key not in SECRET_KEYS:
            raise ValueError(f"setting '{key}' is not a secret")
        row = await self.repo.get_setting(key)
        if row is None:
            return None
        errors: list[str] = []
        value = self._decode_row(key, row, errors)
        return str(value) if value is not None else None

    @staticmethod
    def _webhook_headers_map(raw_headers: Any) -> Mapping[str, Any]:
        headers: Any = raw_headers
        if isinstance(raw_headers, str):
            if not raw_headers.strip():
                return {}
            try:
                headers = json.loads(raw_headers)
            except (TypeError, ValueError):
                return {}
        return headers if isinstance(headers, Mapping) else {}

    async def enable_encryption(self) -> int:
        if not self.secrets.enabled:
            raise SecretKeyError("encryption key is not configured")
        rows = await self.repo.get_settings_map()
        entries: list[dict[str, Any]] = []
        count = 0
        for key in sorted(SECRET_KEYS):
            row = rows.get(key)
            if row is None or bool(row.get("encrypted")):
                continue
            errors: list[str] = []
            plain = self._decode_row(key, row, errors)
            if not plain:
                continue
            ciphertext, encrypted = self.secrets.seal(str(plain))
            if encrypted and ciphertext is not None:
                entries.append(
                    {
                        "key": key,
                        "value": ciphertext,
                        "encrypted": 1,
                        "source": row.get("source") or "ui",
                    }
                )
                count += 1
        if entries:
            await self.repo.set_settings_bulk(entries)
            self._rows = await self.repo.get_settings_map()

        webhook_rows = await self.repo.list_webhooks()
        for row in webhook_rows:
            webhook_id = int(row["id"])
            updates: dict[str, Any] = {}
            raw_secret = row.get("secret")
            if isinstance(raw_secret, str) and raw_secret and not looks_like_ciphertext(raw_secret):
                sealed_secret, encrypted_secret = self.secrets.seal(raw_secret)
                if encrypted_secret and sealed_secret is not None:
                    updates["secret"] = sealed_secret
                    count += 1
            headers = self._webhook_headers_map(row.get("headers"))
            if headers:
                new_headers = dict(headers)
                headers_changed = False
                for name, value in headers.items():
                    if not isinstance(name, str) or not is_sensitive_header(name):
                        continue
                    if not isinstance(value, str) or not value:
                        continue
                    if looks_like_ciphertext(value):
                        continue
                    if _ENV_REF_FULL_RE.match(value.strip()):
                        continue
                    sealed_header = seal_header_value(value, self.secrets)
                    if (
                        isinstance(sealed_header, Mapping)
                        and _HEADER_ENCRYPTED_KEY in sealed_header
                    ):
                        new_headers[name] = dict(sealed_header)
                        headers_changed = True
                        count += 1
                if headers_changed:
                    updates["headers"] = new_headers
            if updates:
                await self.repo.update_webhook(webhook_id, **updates)
        self._webhook_rows_cache = await self.repo.list_webhooks()
        return count

    def encryption_status(
        self,
        db_rows: Mapping[str, dict] | None = None,
        *,
        webhook_rows: Sequence[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        rows = self._rows if db_rows is None else db_rows
        plaintext = 0
        encrypted = 0
        for key in SECRET_KEYS:
            row = rows.get(key)
            if row is None:
                continue
            value = row.get("value")
            if not value:
                continue
            if bool(row.get("encrypted")):
                encrypted += 1
            else:
                plaintext += 1
        if webhook_rows is None:
            snapshot = getattr(self.repo, "_webhook_snapshot", None)
            hook_rows: Sequence[Mapping[str, Any]] = (
                snapshot if snapshot is not None else self._webhook_rows_cache
            )
        else:
            hook_rows = webhook_rows
        for hook_row in hook_rows:
            raw_secret = hook_row.get("secret")
            if isinstance(raw_secret, str) and raw_secret:
                if looks_like_ciphertext(raw_secret):
                    encrypted += 1
                else:
                    plaintext += 1
            headers = self._webhook_headers_map(hook_row.get("headers"))
            for name, value in headers.items():
                if not isinstance(name, str) or not is_sensitive_header(name):
                    continue
                if isinstance(value, Mapping) and _HEADER_ENCRYPTED_KEY in value:
                    if value.get(_HEADER_ENCRYPTED_KEY):
                        encrypted += 1
                elif isinstance(value, str) and value:
                    if looks_like_ciphertext(value):
                        encrypted += 1
                    elif _ENV_REF_FULL_RE.match(value.strip()):
                        continue
                    else:
                        plaintext += 1
        return {
            "enabled": self.secrets.enabled,
            "key_configured": bool(self._bootstrap.encryption_key),
            "plaintext_secrets": plaintext,
            "encrypted_secrets": encrypted,
        }

    async def encryption_status_for_api(
        self, db_rows: Mapping[str, dict] | None = None
    ) -> dict[str, Any]:
        rows = await self.repo.get_settings_map() if db_rows is None else db_rows
        self._rows = rows
        webhook_rows = await self.repo.list_webhooks()
        self._webhook_rows_cache = webhook_rows
        return self.encryption_status(rows, webhook_rows=webhook_rows)

    async def grouped_view(self, locale: str = "en") -> dict[str, list[dict[str, Any]]]:
        locale = locale or "en"
        rows = await self.repo.get_settings_map()
        self._rows = rows
        grouped: dict[str, list[dict[str, Any]]] = {}
        for key, (kind, default, group) in SETTING_KEYS.items():
            row = rows.get(key)
            meta = _meta(key, locale)
            encrypted = bool(row.get("encrypted")) if row else False
            if row is not None:
                source = str(row.get("source") or "default")
            elif key == "security.encryption_key":
                source = "env" if self._bootstrap.encryption_key else "default"
            elif key == "webui.port":
                source = "env" if self._env_value("WEB_UI_PORT") else "default"
            else:
                source = "default"

            decoded: Any
            decode_ok = True
            if key == "security.encryption_key":
                decoded = self._bootstrap.encryption_key
                encrypted = False
            elif row is not None:
                errors: list[str] = []
                decoded = self._decode_row(key, row, errors, locale=locale)
                decode_ok = not errors
            elif key == "webui.port" and source == "env":
                decoded = self._bootstrap.web_ui_port
            else:
                decoded = default

            entry: dict[str, Any] = {
                "key": key,
                "label": meta["label"],
                "source": source,
                "encrypted": encrypted,
                "required": meta["required"],
                "help": meta["help"],
                "readonly": key in _READONLY_KEYS,
            }
            if kind == "secret" or key in SECRET_KEYS:
                secret_text = decoded if isinstance(decoded, str) else None
                entry["configured"] = bool(row is not None or secret_text)
                if not decode_ok:
                    entry["value"] = "••••"
                else:
                    entry["value"] = self.secrets.mask(secret_text)
            else:
                if isinstance(decoded, tuple):
                    entry["value"] = list(decoded)
                else:
                    entry["value"] = decoded
            grouped.setdefault(group, []).append(entry)
        return grouped

    async def validate_current(self, locale: str = "en") -> list[str]:
        locale = locale or "en"
        rows = await self.repo.get_settings_map()
        self._rows = rows
        self._legacy_hide_compat = self._legacy_hide_active(rows)
        self._webhook_rows_cache = await self.repo.list_webhooks()
        active_seed_errors: list[str] = []
        for key, messages in list(self._seed_errors.items()):
            row = rows.get(key)
            if row is not None:
                decode_errors: list[str] = []
                value = self._decode_row(key, row, decode_errors, locale=locale)
                if not decode_errors and not _validate_typed(key, value, locale=locale):
                    self._seed_errors.pop(key, None)
                    continue
            env_name = _KEY_TO_ENV.get(key)
            raw = self._env_value(env_name) if env_name else ""
            if env_name and raw and locale != "en":
                regenerated = _seed_env_messages(env_name, key, raw, locale)
                active_seed_errors.extend(regenerated or messages)
            else:
                active_seed_errors.extend(messages)
        _settings, errors = self._construct(rows, locale=locale)
        return [*self._localized_bootstrap_errors(locale), *active_seed_errors, *errors]

    async def setup_state_snapshot(self) -> dict[str, Any]:
        """Return DB-backed setup values, secret flags, masks and source map."""
        rows = await self.repo.get_settings_map()
        self._rows = rows
        self._legacy_hide_compat = self._legacy_hide_active(rows)
        values: dict[str, Any] = {}
        configured_secrets: list[str] = []
        masked_secrets: dict[str, str] = {}
        sources: dict[str, str] = {}
        for key, (_kind, _default, _group) in SETTING_KEYS.items():
            row = rows.get(key)
            if row is not None:
                source = str(row.get("source") or "default")
            elif key == "security.encryption_key":
                source = "env" if self._bootstrap.encryption_key else "default"
            elif key == "webui.port":
                source = "env" if self._env_value("WEB_UI_PORT") else "default"
            else:
                source = "default"
            sources[key] = source
            if key in SECRET_KEYS:
                if row is None:
                    continue
                raw_value = row.get("value")
                if raw_value is None or raw_value in ("", '""', "null"):
                    continue
                decode_errors: list[str] = []
                decoded = self._decode_row(key, row, decode_errors)
                secret_text = decoded if isinstance(decoded, str) else ""
                if decode_errors:
                    configured_secrets.append(key)
                    masked_secrets[key] = "••••"
                elif secret_text:
                    configured_secrets.append(key)
                    masked_secrets[key] = self.secrets.mask(secret_text)
                continue
            if row is None:
                continue
            decode_errors = []
            decoded = self._decode_row(key, row, decode_errors)
            if isinstance(decoded, tuple):
                decoded = list(decoded)
            values[key] = decoded
        return {
            "values": values,
            "configured_secrets": configured_secrets,
            "masked_secrets": masked_secrets,
            "sources": sources,
        }

    def seeding_summary(self) -> dict[str, Any]:
        return {
            "env_seeded": list(self._env_seeded),
            "legacy_hide_compat": bool(self._legacy_hide_compat),
        }

    # ---- internal Web UI state (excluded from grouped_view / validation) ----

    @staticmethod
    def _validate_internal_key(key: str) -> None:
        if key not in INTERNAL_SETTING_KEYS:
            raise ValueError(f"unknown internal setting key: {key}")

    async def get_internal(self, key: str, default: Any = None) -> Any:
        self._validate_internal_key(key)
        row = await self.repo.get_setting(key)
        if row is None or row.get("value") is None:
            return default
        raw = row.get("value")
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except (TypeError, ValueError):
                return raw
        return raw

    async def set_internal(self, key: str, value: Any, *, source: str = "ui") -> None:
        self._validate_internal_key(key)
        await self.repo.set_setting(key, json.dumps(value), encrypted=0, source=source)

    async def delete_internal(self, key: str) -> bool:
        self._validate_internal_key(key)
        return await self.repo.delete_setting(key)


__all__ = [
    "ConfigStore",
    "ENV_TO_KEY",
    "INTERNAL_SETTING_KEYS",
    "REQUIRED_SETTING_KEYS",
    "SECRET_KEYS",
    "SETTING_KEYS",
    "SETTING_META",
]
