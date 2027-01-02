"""Onboarding service: invite issuance, invite lifecycle, provisioning and linking."""

from __future__ import annotations

import logging
import math
from datetime import timedelta
from typing import Any

from ..clients.http import ApiError
from ..clients.jellyfin import JellyfinClient
from ..clients.questorr import QuestorrClient
from ..clients.seerr import SeerrClient, match_seerr_users
from ..clients.wizarr import WizarrClient
from ..clock import Clock
from ..config import Settings
from ..duration import format_duration
from ..i18n import translate
from ..models import DmFailed, GateBlocked, OperationResult, RelayContent, TargetUser
from ..notifications import Notifier
from ..state import Repository
from . import discord_payload, user_locale
from .webhooks import WebhookService

log = logging.getLogger("usherr.services.onboarding")


def _discord_from_row(discord_id: str, user_row: dict[str, Any] | None) -> dict[str, Any]:
    username = str((user_row or {}).get("discord_username") or "")
    display_name = str((user_row or {}).get("discord_display_name") or username)
    return {
        "id": str(discord_id),
        "username": username,
        "display_name": display_name,
        "roles": [],
    }


class OnboardingService:
    """Issues invites, completes the mapping chain and links existing Seerr users."""

    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        wizarr: WizarrClient,
        jellyfin: JellyfinClient,
        seerr: SeerrClient,
        questorr: QuestorrClient,
        notifier: Notifier,
        clock: Clock,
        webhooks: WebhookService,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.wizarr = wizarr
        self.jellyfin = jellyfin
        self.seerr = seerr
        self.questorr = questorr
        self.notifier = notifier
        self.clock = clock
        self.webhooks = webhooks

    async def _send_dm_safe(self, discord_id: str, text: str) -> bool:
        try:
            return await self.notifier.send_dm(discord_id, text)
        except Exception:
            log.exception("could not DM discord user %s", discord_id)
            return False

    def invite_dm_text(
        self,
        target: TargetUser,
        url: str,
        relay: RelayContent | None = None,
        *,
        guestpass_seconds: int | None = None,
        expires_days: int | None = None,
        locale: str | None = None,
    ) -> str:
        msg_locale = locale or self.settings.discord_locale
        fallback_locale = self.settings.discord_locale
        expiry_days = self.settings.wizarr_expires_days if expires_days is None else expires_days
        parts: list[str] = []
        if relay is not None and relay.dm_message:
            parts.append(relay.dm_message)
        greeting = target.display_name or target.username
        parts.append(
            translate(
                "bot.invite.dm.greeting",
                locale=msg_locale,
                fallback_locale=fallback_locale,
                greeting=greeting,
            )
        )
        parts.append(url)
        if guestpass_seconds is not None:
            duration_text = format_duration(timedelta(seconds=guestpass_seconds), locale=msg_locale)
            if expiry_days:
                parts.append(
                    translate(
                        "bot.invite.dm.guestpass_with_expiry",
                        locale=msg_locale,
                        fallback_locale=fallback_locale,
                        duration=duration_text,
                        days=expiry_days,
                    )
                )
            else:
                parts.append(
                    translate(
                        "bot.invite.dm.guestpass_no_expiry",
                        locale=msg_locale,
                        fallback_locale=fallback_locale,
                        duration=duration_text,
                    )
                )
        else:
            if expiry_days:
                parts.append(
                    translate(
                        "bot.invite.dm.single_use_expires",
                        locale=msg_locale,
                        fallback_locale=fallback_locale,
                        days=expiry_days,
                    )
                )
            else:
                parts.append(
                    translate(
                        "bot.invite.dm.single_use",
                        locale=msg_locale,
                        fallback_locale=fallback_locale,
                    )
                )
        parts.append(
            translate(
                "bot.invite.dm.instructions",
                locale=msg_locale,
                fallback_locale=fallback_locale,
            )
        )
        return "\n\n".join(parts)

    def onboarding_event_data(
        self,
        target: TargetUser,
        source: str,
        guestpass_duration: timedelta | None = None,
    ) -> dict[str, Any]:
        return {
            "discord": discord_payload(target),
            "guild_id": str(self.settings.guild_id or ""),
            "source": source,
            "guestpass": guestpass_duration is not None,
            "duration_seconds": (
                int(guestpass_duration.total_seconds()) if guestpass_duration is not None else None
            ),
        }

    async def issue_invite(
        self,
        target: TargetUser,
        *,
        source: str,
        guestpass_duration: timedelta | None = None,
        replace_invitation: dict[str, Any] | None = None,
        locale: str | None = None,
    ) -> tuple[OperationResult, RelayContent]:
        reply_locale = locale or self.settings.discord_locale
        fallback_locale = self.settings.discord_locale
        relay = RelayContent()
        if self.webhooks.is_enabled():
            try:
                relay = await self.webhooks.run_gate(
                    "onboarding.requested",
                    self.onboarding_event_data(target, source, guestpass_duration),
                )
            except GateBlocked:
                return (
                    OperationResult(
                        ok=False,
                        summary=translate(
                            "bot.invite.gate_blocked_summary",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                        user_facing=translate(
                            "bot.invite.gate_blocked",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                    ),
                    RelayContent(),
                )

        if replace_invitation is not None and replace_invitation.get("status") == "pending":
            old_wizarr_id = replace_invitation.get("wizarr_invite_id")
            if old_wizarr_id is not None:
                try:
                    await self.wizarr.delete_invitation(old_wizarr_id)
                except ApiError as exc:
                    if exc.status != 404:
                        raise
            old_row_id = replace_invitation.get("id")
            if old_row_id is not None:
                await self.repo.update_invitation_by_id(int(old_row_id), status="deleted")

        guestpass_seconds: int | None = None
        label: str | None = None
        if guestpass_duration is not None:
            guestpass_seconds = int(guestpass_duration.total_seconds())
            days = max(1, math.ceil(guestpass_seconds / 86400))
            expires = next(
                (option for option in (1, 7, 30) if option >= days),
                self.settings.wizarr_expires_days,
            )
            duration_value = str(days)
            label = f"guestpass:{target.discord_id} ({target.username})"[:100]
        else:
            expires = self.settings.wizarr_expires_days
            duration_value = self.settings.wizarr_duration

        inv = await self.wizarr.create_invitation(
            target,
            expires_in_days=expires,
            duration=duration_value,
            label=label,
        )
        url = self.wizarr.full_invite_url(inv)
        target_locale = await user_locale(self.repo, self.settings, target.discord_id)
        text = self.invite_dm_text(
            target,
            url,
            relay,
            guestpass_seconds=guestpass_seconds,
            expires_days=expires,
            locale=target_locale,
        )
        if not await self.notifier.send_dm(target.discord_id, text, relay.dm_files):
            try:
                await self.wizarr.delete_invitation(inv.get("id"))
            except Exception:
                log.warning("could not clean up unused invitation %s", inv.get("id"))
            raise DmFailed(f"could not DM user {target.discord_id}")

        await self.repo.upsert_user(
            discord_user_id=target.discord_id,
            discord_username=target.username,
            discord_display_name=target.display_name,
            status="pending",
            source=source,
        )
        invite_id_value = inv.get("id")
        invite_id = str(invite_id_value) if invite_id_value is not None else None
        await self.repo.create_invitation(
            discord_user_id=target.discord_id,
            wizarr_invite_id=invite_id,
            invite_code=inv.get("code"),
            invite_url=url,
            label=label,
            status="pending",
            source=source,
            created_at=self.clock.iso(),
            is_guestpass=guestpass_duration is not None,
        )
        # Historical used/expired rows must not be picked up by later polls.
        await self.repo.mark_invitations_deleted(target.discord_id)
        await self.webhooks.emit(
            "invite.created",
            {
                "discord": discord_payload(target),
                "invite_id": invite_id,
                "invite_code": inv.get("code"),
                "invite_url": url,
                "source": source,
            },
        )
        result = OperationResult(
            ok=True,
            summary=translate(
                "bot.invite.sent.summary",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                username=target.username,
            ),
            user_facing=translate(
                "bot.invite.sent.user_facing",
                locale=reply_locale,
                fallback_locale=fallback_locale,
            ),
        )
        return result, relay

    async def handle_invite(
        self,
        target: TargetUser,
        *,
        admin_mode: bool,
        is_admin: bool,
        channel_id: int | None = None,
        locale: str | None = None,
    ) -> OperationResult:
        reply_locale = locale or self.settings.discord_locale
        admin_locale = self.settings.discord_locale
        fallback_locale = self.settings.discord_locale
        uid = str(target.discord_id)
        if admin_mode:
            if not is_admin:
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.invite.summary.permission_denied",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.invite.admin_permission_required",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                )
            if target.is_bot:
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.common.summary.target_is_bot",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.common.bot_account",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                )
            if not target.in_guild:
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.common.summary.target_not_in_guild",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.invite.admin_member_not_in_server",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                )
            if await self.repo.is_blocklisted(uid):
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.common.summary.user_blocklisted",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.common.blocklisted",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                )
        else:
            if not self.settings.self_serve:
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.invite.summary.self_serve_disabled",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.invite.self_serve.disabled",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                )
            if self.settings.invites_channel_id and channel_id != self.settings.invites_channel_id:
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.invite.summary.wrong_channel",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.invite.self_serve.wrong_channel",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                        channel_id=self.settings.invites_channel_id,
                    ),
                )
            if self.settings.allowed_role_ids and not (
                set(target.roles) & set(self.settings.allowed_role_ids)
            ):
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.invite.summary.role_required",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.invite.self_serve.role_required",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                )
            if await self.repo.is_blocklisted(uid):
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.common.summary.user_blocklisted",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.invite.self_serve.blocklisted",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                )

        user = await self.repo.get_user(uid)
        inv = await self.repo.get_invitation(uid)
        user_status = str((user or {}).get("status") or "")
        inv_status = str((inv or {}).get("status") or "")

        if user_status == "mapped":
            if admin_mode:
                msg = translate(
                    "bot.invite.mapped.admin",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                    username=target.username,
                )
            else:
                msg = translate(
                    "bot.invite.mapped.self",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                )
            return OperationResult(
                ok=True,
                summary=translate(
                    "bot.invite.summary.already_mapped",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=msg,
            )
        if user_status == "used":
            if admin_mode:
                msg = translate(
                    "bot.invite.used.admin",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                    username=target.username,
                )
            else:
                msg = translate(
                    "bot.invite.used.self",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                )
            return OperationResult(
                ok=True,
                summary=translate(
                    "bot.invite.summary.invite_used",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=msg,
            )

        if inv is not None and inv_status == "pending" and inv.get("wizarr_invite_id") is not None:
            live = await self.get_live_invitation(
                inv.get("wizarr_invite_id"), inv.get("invite_code")
            )
            if live is not None:
                live_status = live.get("status")
                if live_status == "pending":
                    try:
                        url = self.wizarr.full_invite_url(live)
                    except ApiError:
                        url = ""
                    if url:
                        await self.repo.update_invitation_by_id(inv["id"], invite_url=url)
                        target_locale = await user_locale(self.repo, self.settings, uid)
                        text = self.invite_dm_text(
                            target,
                            url,
                            expires_days=self.settings.wizarr_expires_days,
                            locale=target_locale,
                        )
                        if await self.notifier.send_dm(uid, text):
                            if admin_mode:
                                await self.notifier.notify_admin(
                                    translate(
                                        "bot.invite.admin.resent",
                                        locale=admin_locale,
                                        fallback_locale=fallback_locale,
                                        uid=uid,
                                        username=target.username,
                                    )
                                )
                                msg = translate(
                                    "bot.invite.resent.admin",
                                    locale=reply_locale,
                                    fallback_locale=fallback_locale,
                                    username=target.username,
                                )
                            else:
                                msg = translate(
                                    "bot.invite.resent.self",
                                    locale=reply_locale,
                                    fallback_locale=fallback_locale,
                                )
                            return OperationResult(
                                ok=True,
                                summary=translate(
                                    "bot.invite.summary.resent",
                                    locale=reply_locale,
                                    fallback_locale=fallback_locale,
                                ),
                                user_facing=msg,
                            )
                        if admin_mode:
                            await self.notifier.notify_admin(
                                translate(
                                    "bot.invite.admin.dm_failed",
                                    locale=admin_locale,
                                    fallback_locale=fallback_locale,
                                    uid=uid,
                                    username=target.username,
                                )
                            )
                            msg = translate(
                                "bot.invite.dm_failed.admin_closed",
                                locale=reply_locale,
                                fallback_locale=fallback_locale,
                                username=target.username,
                            )
                        else:
                            msg = translate(
                                "bot.invite.dm_failed.self_retry",
                                locale=reply_locale,
                                fallback_locale=fallback_locale,
                            )
                        return OperationResult(
                            ok=False,
                            summary=translate(
                                "bot.invite.summary.dm_failed",
                                locale=reply_locale,
                                fallback_locale=fallback_locale,
                            ),
                            user_facing=msg,
                        )
                elif live_status == "used":
                    used_by = live.get("used_by")
                    await self.repo.update_invitation_by_id(
                        inv["id"],
                        status="used",
                        used_by=used_by,
                        used_at=self.clock.iso(),
                    )
                    await self.repo.upsert_user(discord_user_id=uid, status="used")
                    await self.webhooks.emit(
                        "invite.redeemed",
                        {
                            "discord": discord_payload(target),
                            "invite_id": inv.get("wizarr_invite_id"),
                            "used_by": used_by,
                        },
                    )
                    if admin_mode:
                        msg = translate(
                            "bot.invite.used.admin",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                            username=target.username,
                        )
                    else:
                        msg = translate(
                            "bot.invite.used.live_self",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        )
                    return OperationResult(
                        ok=True,
                        summary=translate(
                            "bot.invite.summary.invite_used",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                        user_facing=msg,
                    )

        source = "admin" if admin_mode else "command"
        try:
            result, _relay = await self.issue_invite(target, source=source, locale=reply_locale)
        except DmFailed:
            if admin_mode:
                await self.notifier.notify_admin(
                    translate(
                        "bot.invite.admin.dm_failed",
                        locale=admin_locale,
                        fallback_locale=fallback_locale,
                        uid=uid,
                        username=target.username,
                    )
                )
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.invite.summary.dm_failed_target",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.invite.dm_failed.admin_blocked",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                        username=target.username,
                    ),
                )
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.invite.summary.dm_failed_self",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.invite.dm_failed.self_again",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
            )
        except ApiError as exc:
            log.error("Wizarr invite creation failed: %s", exc)
            await self.notifier.notify_admin(
                translate(
                    "bot.invite.admin.wizarr_failed",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                    uid=uid,
                    error=exc,
                )
            )
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.invite.summary.wizarr_failed",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.invite.wizarr_failed",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
            )
        if admin_mode:
            if not result.ok:
                return result
            await self.notifier.notify_admin(
                translate(
                    "bot.invite.admin.sent",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                    uid=uid,
                    username=target.username,
                )
            )
            return OperationResult(
                ok=True,
                summary=result.summary,
                steps=result.steps,
                user_facing=translate(
                    "bot.invite.sent.admin",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                    username=target.username,
                ),
            )
        return result

    async def get_live_invitation(
        self, wizarr_invite_id: Any, invite_code: Any
    ) -> dict[str, Any] | None:
        try:
            invitations = await self.wizarr.list_invitations()
        except ApiError as exc:
            log.warning("could not list Wizarr invitations: %s", exc)
            return None
        if wizarr_invite_id is not None:
            for item in invitations:
                if (
                    isinstance(item, dict)
                    and item.get("id") is not None
                    and str(item.get("id")) == str(wizarr_invite_id)
                ):
                    return item
        if invite_code:
            for item in invitations:
                if isinstance(item, dict) and item.get("code") == invite_code:
                    return item
        return None

    async def _can_provision(self, uid: str, user_row: dict[str, Any] | None) -> bool:
        status = str((user_row or {}).get("status") or "")
        if status in ("kicked", "guestpass_expired", "expired", "mapped"):
            return False
        return not await self.repo.is_blocklisted(uid)

    async def poll_invitations(self) -> None:
        rows = await self.repo.list_invitations(statuses=("pending", "used"))
        if not rows:
            return
        try:
            invitations = await self.wizarr.list_invitations()
        except ApiError as exc:
            log.warning("poll: Wizarr list failed: %s", exc)
            return
        by_id: dict[str, dict[str, Any]] = {}
        by_code: dict[Any, dict[str, Any]] = {}
        for item in invitations:
            if not isinstance(item, dict):
                continue
            if item.get("id") is not None:
                by_id[str(item["id"])] = item
            if item.get("code"):
                by_code[item["code"]] = item

        for row in rows:
            uid = str(row["discord_user_id"])
            user_row = await self.repo.get_user(uid)
            if not await self._can_provision(uid, user_row):
                continue
            inv: dict[str, Any] | None = None
            if row.get("wizarr_invite_id") is not None:
                inv = by_id.get(str(row["wizarr_invite_id"]))
            if inv is None and row.get("invite_code"):
                inv = by_code.get(row["invite_code"])
            if inv is None:
                continue
            status = inv.get("status")
            if row.get("status") == "pending":
                if status == "expired":
                    await self.repo.update_invitation_by_id(row["id"], status="expired")
                    await self.repo.upsert_user(discord_user_id=uid, status="expired")
                    guestpass = await self.repo.get_active_guestpass(uid)
                    if guestpass is not None and guestpass.get("status") == "pending_redemption":
                        await self.repo.finish_guestpass(
                            guestpass["id"],
                            status="cancelled",
                            ended_at=self.clock.iso(),
                        )
                    continue
                if status != "used":
                    continue
                used_by = inv.get("used_by")
                mapped_at = self.clock.iso()
                await self.repo.update_invitation_by_id(
                    row["id"], status="used", used_by=used_by, used_at=mapped_at
                )
                await self.repo.upsert_user(discord_user_id=uid, status="used")
                await self.webhooks.emit(
                    "invite.redeemed",
                    {
                        "discord": _discord_from_row(uid, user_row),
                        "invite_id": row.get("wizarr_invite_id"),
                        "used_by": used_by,
                    },
                )
                log.info(
                    "invite %s used by %r (discord %s)",
                    row.get("wizarr_invite_id"),
                    used_by,
                    uid,
                )
                if used_by:
                    await self.provision(row, used_by)
            if row.get("status") == "used":
                used_by = inv.get("used_by") or row.get("used_by")
                if used_by:
                    await self.provision(row, used_by)

    async def provision(self, rec: dict[str, Any], used_by: str) -> None:
        uid = str(rec["discord_user_id"])
        user_row = await self.repo.get_user(uid)
        if not await self._can_provision(uid, user_row):
            log.info("provision: skipping non-provisionable discord user %s", uid)
            return
        try:
            used_by = await self.wizarr.resolve_used_by(used_by)
            jf = await self.jellyfin.find_user(used_by)
            if not jf:
                raise ApiError(f"Jellyfin user {used_by!r} not found")
            jf_id_value = jf.get("Id")
            if jf_id_value is None:
                raise ApiError(f"Jellyfin user {used_by!r} has no Id")
            jf_id = str(jf_id_value)
            seerr_user = await self.seerr.ensure_user(jf_id, used_by)
            if not seerr_user:
                raise ApiError(f"Seerr user for {used_by!r} not found after import")
            seerr_id = str(seerr_user["id"])
            await self.questorr.upsert_mapping(
                {
                    "discordUserId": uid,
                    "seerrUserId": seerr_id,
                    "discordUsername": (user_row or {}).get("discord_username") or None,
                    "discordDisplayName": (user_row or {}).get("discord_display_name") or None,
                    "seerrUsername": seerr_user.get("username") or used_by,
                    "seerrDisplayName": seerr_user.get("displayName") or used_by,
                }
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            error_count = int((user_row or {}).get("error_count") or 0) + 1
            log.warning(
                "provision failed for %s (jellyfin %r), attempt %s: %s",
                uid,
                used_by,
                error_count,
                exc,
            )
            await self.repo.upsert_user(discord_user_id=uid, error=error, error_count=error_count)
            if error_count >= 3 and not (user_row or {}).get("admin_notified"):
                await self.repo.upsert_user(discord_user_id=uid, admin_notified=True)
                await self.notifier.notify_admin(
                    translate(
                        "bot.onboarding.admin.linking_failed",
                        locale=self.settings.discord_locale,
                        fallback_locale=self.settings.discord_locale,
                        count=error_count,
                        uid=uid,
                        jellyfin_username=used_by,
                        error=error,
                    )
                )
            return

        latest_user = await self.repo.get_user(uid)
        if not await self._can_provision(uid, latest_user):
            log.warning(
                "provision: discord user %s became non-provisionable; not writing mapped",
                uid,
            )
            return
        mapped_at = self.clock.iso()
        await self.repo.update_invitation_by_id(rec["id"], used_by=used_by, used_at=mapped_at)
        await self.repo.upsert_user(
            discord_user_id=uid,
            status="mapped",
            jellyfin_user_id=jf_id,
            jellyfin_username=used_by,
            seerr_user_id=seerr_id,
            mapped_at=mapped_at,
            error=None,
            error_count=0,
            admin_notified=False,
        )
        guestpass = await self.repo.get_active_guestpass(uid)
        if guestpass is not None and guestpass.get("status") == "pending_redemption":
            expires_at = (
                self.clock.now() + timedelta(seconds=int(guestpass["duration_seconds"]))
            ).isoformat(timespec="seconds")
            await self.repo.upsert_active_guestpass(
                discord_user_id=uid,
                status="active",
                jellyfin_user_id=jf_id,
                expires_at=expires_at,
            )
            await self.webhooks.emit(
                "user.guestpass.granted",
                {
                    "discord": _discord_from_row(uid, user_row),
                    "jellyfin_user_id": jf_id,
                    "expires_at": expires_at,
                    "action": guestpass.get("action") or "disable",
                },
            )

        if not self.settings.legacy_hide_channels and self.settings.member_role_id:
            role_swapped = await self.notifier.swap_onboarding_roles(uid)
            await self.repo.upsert_user(discord_user_id=uid, role_swapped=role_swapped)
        if self.settings.legacy_hide_channels:
            hidden = await self.notifier.hide_invite_channel(uid)
            await self.repo.upsert_user(discord_user_id=uid, channel_hidden=hidden)
        await self.webhooks.emit(
            "user.mapped",
            {
                "discord": _discord_from_row(uid, user_row),
                "jellyfin_user_id": jf_id,
                "jellyfin_username": used_by,
                "seerr_user_id": seerr_id,
            },
        )
        await self._send_dm_safe(
            uid,
            translate(
                "bot.onboarding.dm.mapped",
                locale=await user_locale(self.repo, self.settings, uid),
                fallback_locale=self.settings.discord_locale,
            ),
        )
        username = (user_row or {}).get("discord_username") or ""
        await self.notifier.notify_admin(
            translate(
                "bot.onboarding.admin.mapped",
                locale=self.settings.discord_locale,
                fallback_locale=self.settings.discord_locale,
                uid=uid,
                username=username,
                seerr_id=seerr_id,
                jellyfin_username=used_by,
            )
        )
        log.info(
            "mapped discord %s -> seerr %s (jellyfin %s / %s)",
            uid,
            seerr_id,
            used_by,
            jf_id,
        )

    async def link_existing(
        self,
        target: TargetUser,
        seerr_user_query: str,
        actor: str = "",
        *,
        locale: str | None = None,
    ) -> OperationResult:
        reply_locale = locale or self.settings.discord_locale
        admin_locale = self.settings.discord_locale
        fallback_locale = self.settings.discord_locale
        uid = str(target.discord_id)
        if target.is_bot:
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.common.summary.target_is_bot",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.common.bot_account",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
            )
        if not target.in_guild:
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.common.summary.target_not_in_guild",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.onboarding.link.member_not_in_server",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
            )
        try:
            users = await self.questorr.seerr_users()
        except ApiError as exc:
            log.error("link-existing: could not list Seerr users: %s", exc)
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.onboarding.link.summary.list_failed",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.onboarding.link.list_failed",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                    error=exc,
                ),
            )
        matches = match_seerr_users(users, seerr_user_query)
        if not matches:
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.onboarding.link.summary.no_match",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.onboarding.link.no_match",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                    query=seerr_user_query,
                ),
            )
        if len(matches) > 1:
            listing = ", ".join(
                f"{m.get('displayName') or m.get('username')} (#{m.get('id')})" for m in matches[:8]
            )
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.onboarding.link.summary.multiple_matches",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.onboarding.link.multiple_matches",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                    query=seerr_user_query,
                    listing=listing,
                ),
            )
        su = matches[0]
        seerr_id = str(su["id"])
        try:
            await self.questorr.upsert_mapping(
                {
                    "discordUserId": uid,
                    "seerrUserId": seerr_id,
                    "discordUsername": target.username,
                    "discordDisplayName": target.display_name,
                    "seerrUsername": su.get("username") or None,
                    "seerrDisplayName": su.get("displayName") or su.get("username") or None,
                }
            )
        except ApiError as exc:
            log.error("link-existing: Questorr rejected mapping: %s", exc)
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.onboarding.link.summary.rejected",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.onboarding.link.rejected",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                    error=exc,
                ),
            )

        inv = await self.repo.get_invitation(uid)
        if inv is not None and inv.get("status") == "pending":
            if inv.get("wizarr_invite_id") is not None:
                try:
                    await self.wizarr.delete_invitation(inv["wizarr_invite_id"])
                except ApiError as exc:
                    if exc.status != 404:
                        log.warning(
                            "link-existing: could not delete pending invitation %s",
                            inv.get("wizarr_invite_id"),
                        )
                except Exception:
                    log.warning(
                        "link-existing: could not delete pending invitation %s",
                        inv.get("wizarr_invite_id"),
                    )
            await self.repo.update_invitation_by_id(inv["id"], status="deleted")

        mapped_at = self.clock.iso()
        await self.repo.upsert_user(
            discord_user_id=uid,
            discord_username=target.username,
            discord_display_name=target.display_name,
            status="mapped",
            source="manual",
            seerr_user_id=seerr_id,
            mapped_at=mapped_at,
            error=None,
            error_count=0,
            admin_notified=False,
        )
        if not self.settings.legacy_hide_channels and self.settings.member_role_id:
            role_swapped = await self.notifier.swap_onboarding_roles(uid)
            await self.repo.upsert_user(discord_user_id=uid, role_swapped=role_swapped)
        hidden: bool | None = None
        if self.settings.legacy_hide_channels:
            hidden = await self.notifier.hide_invite_channel(uid)
            await self.repo.upsert_user(discord_user_id=uid, channel_hidden=hidden)
        await self._send_dm_safe(
            uid,
            translate(
                "bot.onboarding.dm.mapped",
                locale=await user_locale(self.repo, self.settings, uid),
                fallback_locale=fallback_locale,
            ),
        )
        seerr_display = su.get("username") or su.get("displayName")
        if actor:
            admin_notice = translate(
                "bot.onboarding.admin.linked_by",
                locale=admin_locale,
                fallback_locale=fallback_locale,
                uid=uid,
                username=target.username,
                seerr_username=seerr_display,
                seerr_id=seerr_id,
                actor=actor,
            )
        else:
            admin_notice = translate(
                "bot.onboarding.admin.linked",
                locale=admin_locale,
                fallback_locale=fallback_locale,
                uid=uid,
                username=target.username,
                seerr_username=seerr_display,
                seerr_id=seerr_id,
            )
        await self.notifier.notify_admin(admin_notice)
        event_user = await self.repo.get_user(uid)
        await self.webhooks.emit(
            "user.mapped",
            {
                "discord": discord_payload(target),
                "jellyfin_user_id": (event_user or {}).get("jellyfin_user_id") or "",
                "jellyfin_username": (event_user or {}).get("jellyfin_username") or "",
                "seerr_user_id": seerr_id,
            },
        )
        display = su.get("displayName") or su.get("username")
        if hidden is True:
            msg = translate(
                "bot.onboarding.link.done_hidden",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                display_name=target.display_name,
                seerr_username=display,
                seerr_id=seerr_id,
            )
        elif self.settings.legacy_hide_channels and self.settings.invites_channel_id:
            msg = translate(
                "bot.onboarding.link.done_hide_failed",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                display_name=target.display_name,
                seerr_username=display,
                seerr_id=seerr_id,
            )
        else:
            msg = translate(
                "bot.onboarding.link.done",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                display_name=target.display_name,
                seerr_username=display,
                seerr_id=seerr_id,
            )
        log.info(
            "manually linked discord %s (%s) -> seerr %s (%s)",
            uid,
            target.username,
            seerr_id,
            su.get("username") or su.get("displayName"),
        )
        return OperationResult(
            ok=True,
            summary=translate(
                "bot.onboarding.link.summary.done",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                username=target.username,
                seerr_id=seerr_id,
            ),
            user_facing=msg[:1900],
        )

    async def backfill_hidden_channels(self) -> None:
        if not self.settings.hide_invite_channel or not self.settings.invites_channel_id:
            return
        users = await self.repo.list_users(statuses=("mapped",))
        for user in users:
            if user.get("channel_hidden"):
                continue
            uid = str(user["discord_user_id"])
            hidden = await self.notifier.hide_invite_channel(uid)
            await self.repo.upsert_user(discord_user_id=uid, channel_hidden=hidden)

    async def backfill_role_swaps(self) -> None:
        if self.settings.legacy_hide_channels or self.settings.member_role_id is None:
            return
        users = await self.repo.list_users(statuses=("mapped",))
        for user in users:
            if user.get("role_swapped") is True or user.get("role_swapped") == 1:
                continue
            uid = str(user["discord_user_id"])
            swapped = await self.notifier.swap_onboarding_roles(uid)
            await self.repo.upsert_user(discord_user_id=uid, role_swapped=swapped)
