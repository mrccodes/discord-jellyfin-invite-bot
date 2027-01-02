"""In-process background job runner for connection tests and admin actions."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

import aiohttp
import discord

from ..clients.http import ApiError, http_json
from ..clients.questorr import QuestorrClient
from ..clients.wizarr import WizarrClient
from ..config import Settings
from ..i18n import translate

log = logging.getLogger("usherr.webui.jobs")

JOB_KINDS: frozenset[str] = frozenset(
    {
        "test_discord",
        "check_discord_guild",
        "test_wizarr",
        "discover_wizarr_servers",
        "test_jellyfin",
        "test_seerr",
        "test_questorr",
        "test_webhook",
        "apply_encryption",
    }
)

DEFAULT_JOB_TIMEOUT = 120.0
_DISCORD_API_BASE = "https://discord.com/api/v10"
_DISCORD_ME_URL = f"{_DISCORD_API_BASE}/users/@me"
_DISCORD_OAUTH_AUTHORIZE_URL = "https://discord.com/oauth2/authorize"


async def _discord_get_json(
    session: aiohttp.ClientSession,
    url: str,
    headers: dict[str, str],
    timeout: aiohttp.ClientTimeout,
    locale: str = "en",
) -> tuple[int, Any, str | None]:
    """GET a Discord REST endpoint and decode JSON, returning errors as text."""
    try:
        async with session.get(url, headers=headers, timeout=timeout) as response:
            status = response.status
            text = await response.text()
    except (TimeoutError, aiohttp.ClientError) as exc:
        return 0, None, f"{type(exc).__name__}: {exc}"
    if not text.strip():
        return status, None, None
    try:
        return status, json.loads(text), None
    except ValueError:
        return (
            status,
            None,
            translate(
                "api.jobs.discord.invalidJson",
                locale=locale,
                default="Discord API returned invalid JSON",
            ),
        )


def _normalize_id_name(items: Any, kind: str) -> list[dict[str, Any]]:
    if isinstance(items, dict):
        for key in (kind, "items", "results", "data"):
            value = items.get(key)
            if isinstance(value, list):
                items = value
                break
        else:
            items = []
    if not isinstance(items, list):
        return []
    singular = "server" if kind == "servers" else "library"
    out: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            raw_id = item.get("id")
            if raw_id is None:
                raw_id = item.get(f"{singular}_id")
            if raw_id is None:
                raw_id = item.get("value")
            name = item.get("name") or item.get("title") or raw_id
            out.append({"id": raw_id, "name": str(name) if name is not None else ""})
        else:
            out.append({"id": item, "name": str(item)})
    return out


class JobManager:
    """Runs short-lived background jobs and tracks their status."""

    def __init__(self, runtime: Any, *, timeout: float = DEFAULT_JOB_TIMEOUT) -> None:
        self.runtime = runtime
        self.timeout = float(timeout)
        self._jobs: dict[str, dict[str, Any]] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    async def submit(self, kind: str, target: Any = None, *, locale: str = "en") -> str:
        if kind not in JOB_KINDS:
            raise ValueError(f"unknown job kind: {kind}")
        locale = locale or "en"
        job_id = f"job_{uuid4().hex}"
        self._jobs[job_id] = {
            "id": job_id,
            "kind": kind,
            "target": target,
            "locale": locale,
            "status": "queued",
            "progress": 0,
            "result": None,
            "error": None,
        }
        task = asyncio.create_task(
            self._run(job_id, kind, target, locale), name=f"usherr-job-{kind}"
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job_id

    def get(self, job_id: str) -> dict[str, Any] | None:
        record = self._jobs.get(job_id)
        return self._snapshot(record) if record is not None else None

    def list_jobs(self) -> list[dict[str, Any]]:
        return [self._snapshot(record) for record in self._jobs.values()]

    @staticmethod
    def _snapshot(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": record["id"],
            "kind": record["kind"],
            "status": record["status"],
            "progress": record["progress"],
            "result": record["result"],
            "error": record["error"],
        }

    async def shutdown(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    async def _run(self, job_id: str, kind: str, target: Any, locale: str) -> None:
        record = self._jobs[job_id]
        record["status"] = "running"
        record["progress"] = 5
        try:
            result = await asyncio.wait_for(
                self._execute(kind, target, locale), timeout=self.timeout
            )
        except TimeoutError:
            error = translate(
                "api.jobs.timedOut",
                locale=locale,
                default="job timed out after {{timeout}}s",
                timeout=f"{self.timeout:g}",
            )
            record["status"] = "failed"
            record["error"] = error
            record["result"] = {"ok": False, "error": error}
            log.warning("job %s (%s) timed out", job_id, kind)
            return
        except asyncio.CancelledError:
            record["status"] = "failed"
            record["error"] = translate(
                "api.jobs.cancelled",
                locale=locale,
                default="job cancelled",
            )
            raise
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            record["status"] = "failed"
            record["error"] = error
            record["result"] = {"ok": False, "error": error}
            log.warning("job %s (%s) failed: %s", job_id, kind, error)
            return

        record["result"] = result
        record["progress"] = 100
        if isinstance(result, dict) and result.get("ok") is False:
            message = (
                result.get("error")
                or result.get("detail")
                or translate("api.jobs.failed", locale=locale, default="job failed")
            )
            record["status"] = "failed"
            record["error"] = str(message)
        else:
            record["status"] = "done"
            record["error"] = None

    async def _settings(self) -> Settings:
        config_store = getattr(self.runtime, "config_store", None)
        if config_store is not None:
            try:
                result: Settings = await config_store.get_settings()
                return result
            except Exception:
                log.exception("could not refresh settings for job; using runtime snapshot")
        settings: Settings = self.runtime.settings
        return settings

    def _session(self) -> aiohttp.ClientSession:
        session: aiohttp.ClientSession = self.runtime.session
        return session

    async def _execute(self, kind: str, target: Any, locale: str) -> dict[str, Any]:
        if kind in ("test_discord", "check_discord_guild"):
            return await self._check_discord_guild(locale)
        if kind == "test_wizarr":
            return await self._test_wizarr()
        if kind == "discover_wizarr_servers":
            return await self._discover_wizarr(locale)
        if kind == "test_jellyfin":
            return await self._test_jellyfin(locale)
        if kind == "test_seerr":
            return await self._test_seerr()
        if kind == "test_questorr":
            return await self._test_questorr()
        if kind == "test_webhook":
            return await self._test_webhook(target, locale)
        if kind == "apply_encryption":
            return await self._apply_encryption(locale)
        raise ValueError(f"unknown job kind: {kind}")

    async def _check_discord_guild(self, locale: str = "en") -> dict[str, Any]:
        locale = locale or "en"
        settings = await self._settings()
        token = (settings.discord_token or "").strip()
        token_label = translate("api.jobs.discord.tokenLabel", locale=locale, default="Bot token")
        token_missing = translate(
            "api.jobs.discord.tokenMissing",
            locale=locale,
            default="Discord token is not configured",
        )
        if not token:
            return {
                "ok": False,
                "error": token_missing,
                "invite_url": None,
                "checks": [
                    {
                        "label": token_label,
                        "ok": False,
                        "detail": token_missing,
                    }
                ],
            }
        session = self._session()
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        headers = {"Authorization": f"Bot {token}"}
        checks: list[dict[str, Any]] = []

        status, me, parse_error = await _discord_get_json(
            session, _DISCORD_ME_URL, headers, timeout, locale=locale
        )
        if status == 401:
            return {
                "ok": False,
                "error": translate(
                    "api.jobs.discord.invalidToken",
                    locale=locale,
                    default=(
                        "Invalid Discord bot token (401 Unauthorized): copy a fresh token from "
                        "Discord Developer Portal -> your app -> Bot -> Reset Token and paste it "
                        "in Setup -> Discord."
                    ),
                ),
                "invite_url": None,
                "checks": [
                    {
                        "label": token_label,
                        "ok": False,
                        "detail": translate(
                            "api.jobs.discord.rejectedToken",
                            locale=locale,
                            default="Discord rejected the token (401 Unauthorized).",
                        ),
                    }
                ],
            }
        if status != 200:
            detail = parse_error or translate(
                "api.jobs.discord.apiHttp",
                locale=locale,
                default="Discord API HTTP {{status}}",
                status=status,
            )
            return {
                "ok": False,
                "error": translate(
                    "api.jobs.discord.verifyTokenFailed",
                    locale=locale,
                    default="Could not verify Discord bot token: {{detail}}",
                    detail=detail,
                ),
                "invite_url": None,
                "checks": [{"label": token_label, "ok": False, "detail": detail}],
            }
        if parse_error is not None:
            return {
                "ok": False,
                "error": parse_error,
                "invite_url": None,
                "checks": [{"label": token_label, "ok": False, "detail": parse_error}],
            }
        if not isinstance(me, dict) or not me.get("id"):
            unexpected = translate(
                "api.jobs.discord.unexpectedResponse",
                locale=locale,
                default="unexpected Discord API response",
            )
            return {
                "ok": False,
                "error": unexpected,
                "invite_url": None,
                "checks": [
                    {
                        "label": token_label,
                        "ok": False,
                        "detail": unexpected,
                    }
                ],
            }

        bot_id = str(me["id"])
        username = me.get("username")
        checks.append(
            {
                "label": token_label,
                "ok": True,
                "detail": translate(
                    "api.jobs.discord.authenticated",
                    locale=locale,
                    default="Authenticated as {{username}} ({{id}}).",
                    username=username or "bot",
                    id=bot_id,
                ),
            }
        )

        legacy_channels = getattr(settings, "legacy_hide_channels", ()) or ()
        legacy_hiding = bool(legacy_channels)
        # Discord's own English permission names are technical identifiers.
        required_flags: list[tuple[str, str]] = [
            ("view_channel", "View Channels"),
            ("send_messages", "Send Messages"),
            ("manage_roles", "Manage Roles"),
            ("kick_members", "Kick Members"),
        ]
        if legacy_hiding:
            required_flags.append(("manage_channels", "Manage Channels"))

        invite_permissions = discord.Permissions(
            view_channel=True,
            send_messages=True,
            manage_roles=True,
            kick_members=True,
            manage_channels=legacy_hiding,
        )
        invite_permissions_value = int(invite_permissions.value)
        invite_url = f"{_DISCORD_OAUTH_AUTHORIZE_URL}?" + urlencode(
            {
                "client_id": bot_id,
                "scope": "bot applications.commands",
                "permissions": str(invite_permissions_value),
            }
        )

        guild_access_label = translate(
            "api.jobs.discord.guildAccessLabel",
            locale=locale,
            default="Guild membership/access",
        )
        guild_id = getattr(settings, "guild_id", None)
        if guild_id is None:
            checks.append(
                {
                    "label": translate(
                        "api.jobs.discord.guildConfigLabel",
                        locale=locale,
                        default="Guild configuration",
                    ),
                    "ok": True,
                    "detail": translate(
                        "api.jobs.discord.noGuild",
                        locale=locale,
                        default=(
                            "No guild ID configured; slash commands sync globally (up to 1 hour)."
                        ),
                    ),
                }
            )
            return {
                "ok": True,
                "username": username,
                "bot_id": bot_id,
                "guild_id": None,
                "invite_url": invite_url,
                "permissions": invite_permissions_value,
                "checks": checks,
            }

        guild_id_text = str(guild_id)
        status, guild, parse_error = await _discord_get_json(
            session,
            f"{_DISCORD_API_BASE}/guilds/{guild_id_text}",
            headers,
            timeout,
            locale=locale,
        )
        if status in (403, 404):
            checks.append(
                {
                    "label": guild_access_label,
                    "ok": False,
                    "detail": translate(
                        "api.jobs.discord.guildAccessDetail",
                        locale=locale,
                        default=(
                            "Discord returned HTTP {{status}} (Missing Access / 50001) for guild "
                            "{{guild}}; the bot is not in the guild or lacks access."
                        ),
                        status=status,
                        guild=guild_id_text,
                    ),
                }
            )
            return {
                "ok": False,
                "error": translate(
                    "api.jobs.discord.missingAccessError",
                    locale=locale,
                    default=(
                        "Discord returned Missing Access (50001): the bot is not in guild "
                        "{{guild}} or lacks access. Invite it using the link below with "
                        "both `bot` and `applications.commands` scopes."
                    ),
                    guild=guild_id_text,
                ),
                "invite_url": invite_url,
                "guild_id": guild_id,
                "permissions": invite_permissions_value,
                "checks": checks,
            }
        if status != 200 or parse_error is not None:
            detail = parse_error or translate(
                "api.jobs.discord.guildHttpError",
                locale=locale,
                default="Discord API HTTP {{status}} checking guild {{guild}}",
                status=status,
                guild=guild_id_text,
            )
            checks.append({"label": guild_access_label, "ok": False, "detail": detail})
            return {
                "ok": False,
                "error": translate(
                    "api.jobs.discord.verifyGuildFailed",
                    locale=locale,
                    default="Could not verify guild access: {{detail}}",
                    detail=detail,
                ),
                "invite_url": invite_url,
                "guild_id": guild_id,
                "permissions": invite_permissions_value,
                "checks": checks,
            }
        guild_name = guild.get("name") if isinstance(guild, dict) else None
        if guild_name:
            guild_detail = translate(
                "api.jobs.discord.guildAccessOkNamed",
                locale=locale,
                default="Bot has access to guild {{guild}} ({{name}})",
                guild=guild_id_text,
                name=guild_name,
            )
        else:
            guild_detail = translate(
                "api.jobs.discord.guildAccessOk",
                locale=locale,
                default="Bot has access to guild {{guild}}",
                guild=guild_id_text,
            )
        checks.append({"label": guild_access_label, "ok": True, "detail": guild_detail})

        member_url = f"{_DISCORD_API_BASE}/guilds/{guild_id_text}/members/@me"
        member_status, member, member_error = await _discord_get_json(
            session, member_url, headers, timeout, locale=locale
        )
        if member_status != 200:
            fallback_url = f"{_DISCORD_API_BASE}/guilds/{guild_id_text}/members/{bot_id}"
            member_status, member, member_error = await _discord_get_json(
                session, fallback_url, headers, timeout, locale=locale
            )
        if member_status != 200 or member_error is not None or not isinstance(member, dict):
            detail = member_error or translate(
                "api.jobs.discord.memberHttpError",
                locale=locale,
                default="Discord API HTTP {{status}} reading bot member in guild {{guild}}",
                status=member_status,
                guild=guild_id_text,
            )
            checks.append(
                {
                    "label": translate(
                        "api.jobs.discord.guildMemberLookupLabel",
                        locale=locale,
                        default="Guild member lookup",
                    ),
                    "ok": False,
                    "detail": detail,
                }
            )
            return {
                "ok": False,
                "error": translate(
                    "api.jobs.discord.readPermissionsFailed",
                    locale=locale,
                    default="Could not read bot permissions in guild {{guild}}: {{detail}}",
                    guild=guild_id_text,
                    detail=detail,
                ),
                "invite_url": invite_url,
                "guild_id": guild_id,
                "permissions": invite_permissions_value,
                "checks": checks,
            }

        member_role_ids = {str(role_id) for role_id in (member.get("roles") or [])}
        effective_bits = 0
        guild_roles = guild.get("roles", []) if isinstance(guild, dict) else []
        if isinstance(guild_roles, list):
            for role in guild_roles:
                if not isinstance(role, dict):
                    continue
                role_id = str(role.get("id", ""))
                if role_id == guild_id_text or role_id in member_role_ids:
                    try:
                        effective_bits |= int(role.get("permissions", 0))
                    except (TypeError, ValueError):
                        continue
        effective = discord.Permissions(effective_bits)
        is_admin = bool(getattr(effective, "administrator", False))

        checks.append(
            {
                "label": translate(
                    "api.jobs.discord.scopeLabel",
                    locale=locale,
                    default="applications.commands scope",
                ),
                "ok": True,
                "detail": translate(
                    "api.jobs.discord.scopeDetail",
                    locale=locale,
                    default=(
                        "Ensure bot + applications.commands were selected when inviting; "
                        "re-invite with the link below if slash-command sync fails with 50001"
                    ),
                ),
            }
        )
        missing: list[str] = []
        for attr, label in required_flags:
            granted = is_admin or bool(getattr(effective, attr, False))
            checks.append(
                {
                    "label": translate(
                        "api.jobs.discord.permissionLabel",
                        locale=locale,
                        default="Permission: {{name}}",
                        name=label,
                    ),
                    "ok": granted,
                    "detail": translate(
                        "api.jobs.discord.granted",
                        locale=locale,
                        default="Granted",
                    )
                    if granted
                    else translate(
                        "api.jobs.discord.missingGuildPermissions",
                        locale=locale,
                        default="Missing in guild permissions",
                    ),
                }
            )
            if not granted:
                missing.append(label)

        result: dict[str, Any] = {
            "ok": not missing,
            "username": username,
            "bot_id": bot_id,
            "guild_id": guild_id,
            "guild_name": guild_name,
            "invite_url": invite_url,
            "permissions": int(effective.value),
            "checks": checks,
        }
        if missing:
            missing_text = ", ".join(missing)
            result["missing_permissions"] = missing
            result["error"] = translate(
                "api.jobs.discord.missingPermissionsError",
                locale=locale,
                default=(
                    "Bot is missing required permissions in guild {{guild}}: "
                    "{{permissions}}. Re-invite the bot using the link below with both "
                    "`bot` and `applications.commands` scopes, or grant the permissions to "
                    "the bot's role."
                ),
                guild=guild_id_text,
                permissions=missing_text,
            )
        return result

    async def _test_wizarr(self) -> dict[str, Any]:
        settings = await self._settings()
        client = WizarrClient(self._session(), settings)
        invitations = await client.list_invitations()
        return {"ok": True, "invitation_count": len(invitations)}

    async def _discover_wizarr(self, locale: str = "en") -> dict[str, Any]:
        locale = locale or "en"
        settings = await self._settings()
        base = (settings.wizarr_url or "").strip()
        api_key = (settings.wizarr_api_key or "").strip()
        if not base or not api_key:
            return {
                "ok": False,
                "error": translate(
                    "api.jobs.wizarr.notConfigured",
                    locale=locale,
                    default="Wizarr URL and API key must be configured and tested first.",
                ),
            }
        session = self._session()
        headers = {"X-API-Key": api_key}
        try:
            servers_data = await http_json(session, "GET", f"{base}/api/servers", headers=headers)
            libraries_data = await http_json(
                session, "GET", f"{base}/api/libraries", headers=headers
            )
        except ApiError as exc:
            return {
                "ok": False,
                "error": translate(
                    "api.jobs.wizarr.discoveryFailed",
                    locale=locale,
                    default="Wizarr discovery failed: {{error}}",
                    error=str(exc),
                ),
            }
        except Exception as exc:
            return {
                "ok": False,
                "error": translate(
                    "api.jobs.wizarr.discoveryFailed",
                    locale=locale,
                    default="Wizarr discovery failed: {{error}}",
                    error=str(exc),
                ),
            }
        return {
            "ok": True,
            "servers": _normalize_id_name(servers_data, "servers"),
            "libraries": _normalize_id_name(libraries_data, "libraries"),
        }

    async def _test_jellyfin(self, locale: str = "en") -> dict[str, Any]:
        locale = locale or "en"
        settings = await self._settings()
        session = self._session()
        headers = {"Authorization": f'MediaBrowser Token="{settings.jellyfin_api_key}"'}
        users = await http_json(session, "GET", f"{settings.jellyfin_url}/Users", headers=headers)
        if not isinstance(users, list):
            raise ApiError(
                translate(
                    "api.jobs.jellyfin.unexpectedResponse",
                    locale=locale,
                    default="unexpected Jellyfin /Users response: {{response}}",
                    response=str(users)[:200],
                )
            )
        return {"ok": True, "user_count": len(users)}

    async def _test_seerr(self) -> dict[str, Any]:
        settings = await self._settings()
        session = self._session()
        headers = {"X-Api-Key": settings.seerr_api_key}
        await http_json(session, "GET", f"{settings.seerr_api_url}/user?take=1", headers=headers)
        return {"ok": True}

    async def _test_questorr(self) -> dict[str, Any]:
        settings = await self._settings()
        client = QuestorrClient(self._session(), settings)
        users = await client.seerr_users()
        return {"ok": True, "user_count": len(users)}

    async def _resolve_hook_name(self, target: Any, locale: str = "en") -> str:
        locale = locale or "en"
        if target is None:
            raise ValueError(
                translate(
                    "api.jobs.webhook.targetRequired",
                    locale=locale,
                    default="webhook target is required",
                )
            )
        if isinstance(target, str) and not target.strip().isdigit():
            return target.strip()
        raw = str(target).strip()
        repo = getattr(self.runtime, "repo", None)
        if repo is not None:
            row = None
            if raw.isdigit():
                row = await repo.get_webhook(int(raw))
            if row is None:
                row = await repo.get_webhook_by_name(raw)
            if row is not None:
                return str(row["name"])
        return raw

    async def _test_webhook(self, target: Any, locale: str = "en") -> dict[str, Any]:
        locale = locale or "en"
        name = await self._resolve_hook_name(target, locale=locale)
        webhooks = self.runtime.webhooks
        if webhooks is None:
            return {
                "ok": False,
                "detail": translate(
                    "api.jobs.webhook.serviceUnavailable",
                    locale=locale,
                    default="webhook service is not available",
                ),
            }
        ok, detail = await webhooks.send_test_event(name)
        return {"ok": bool(ok), "detail": detail}

    async def _apply_encryption(self, locale: str = "en") -> dict[str, Any]:
        locale = locale or "en"
        config_store = self.runtime.config_store
        if config_store is None:
            return {
                "ok": False,
                "error": translate(
                    "api.jobs.storeUnavailable",
                    locale=locale,
                    default="configuration store is not available",
                ),
            }
        count = await config_store.enable_encryption()
        return {"ok": True, "encrypted_count": count}


__all__ = ["JOB_KINDS", "JobManager"]
