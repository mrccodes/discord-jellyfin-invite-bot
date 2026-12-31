"""Membership service: join/leave/role-change webhook and auto-invite logic."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from ..clients.http import ApiError
from ..clock import Clock
from ..config import Settings
from ..models import DmFailed, OperationResult, TargetUser
from ..notifications import Notifier
from ..state import Repository
from . import discord_payload
from .onboarding import OnboardingService
from .webhooks import WebhookService

log = logging.getLogger("usherr.services.membership")


class MembershipService:
    """Handles Discord membership events and translates them into onboarding work."""

    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        notifier: Notifier,
        clock: Clock,
        webhooks: WebhookService,
        onboarding: OnboardingService,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.notifier = notifier
        self.clock = clock
        self.webhooks = webhooks
        self.onboarding = onboarding

    async def on_member_join(self, target: TargetUser) -> OperationResult:
        uid = str(target.discord_id)
        if target.is_bot or (self.settings.guild_id and not target.in_guild):
            return OperationResult(ok=True, summary="Ignored member join", user_facing="")

        await self.webhooks.emit(
            "member.joined",
            {
                "discord": discord_payload(target),
                "guild_id": str(self.settings.guild_id or ""),
            },
        )

        if self.settings.user_default_discord_role_id:
            try:
                await self.notifier.grant_default_role(uid)
            except Exception:
                log.exception("default role assignment failed for %s", uid)

        if await self.repo.is_blocklisted(uid):
            await self.notifier.notify_admin(
                f"🚫 Blocklisted user <@{uid}> (`{target.username}`) rejoined; no invite sent."
            )
            return OperationResult(
                ok=True,
                summary="Blocklisted user rejoined; no invite sent",
                user_facing="",
            )

        if not self.settings.auto_invite:
            return OperationResult(ok=True, summary="Auto-invite disabled", user_facing="")

        user = await self.repo.get_user(uid)
        inv = await self.repo.get_invitation(uid)
        user_status = str((user or {}).get("status") or "")
        inv_status = str((inv or {}).get("status") or "")
        if user_status == "mapped":
            return OperationResult(ok=True, summary="Already mapped", user_facing="")
        if user_status == "used":
            return OperationResult(
                ok=True, summary="Invite already used; finishing link", user_facing=""
            )
        if inv is not None and inv_status == "pending" and inv.get("wizarr_invite_id") is not None:
            live = await self.onboarding.get_live_invitation(
                inv.get("wizarr_invite_id"), inv.get("invite_code")
            )
            if live is not None:
                live_status = live.get("status")
                if live_status == "pending":
                    try:
                        url = self.onboarding.wizarr.full_invite_url(live)
                    except ApiError:
                        url = ""
                    if url:
                        await self.repo.update_invitation_by_id(inv["id"], invite_url=url)
                        text = self.onboarding.invite_dm_text(
                            target,
                            url,
                            expires_days=self.settings.wizarr_expires_days,
                        )
                        await self.notifier.send_dm(uid, text)
                        log.info(
                            "auto-invite: re-sent pending invite to %s (%s)",
                            uid,
                            target.username,
                        )
                        return OperationResult(
                            ok=True, summary="Pending invite re-sent", user_facing=""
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
                    return OperationResult(
                        ok=True,
                        summary="Invite already used; finishing link",
                        user_facing="",
                    )

        try:
            result, _relay = await self.onboarding.issue_invite(target, source="auto")
            if result.ok:
                log.info("auto-invite: sent invite to new member %s (%s)", uid, target.username)
            return result
        except DmFailed:
            log.info("auto-invite: %s (%s) has DMs closed", uid, target.username)
            await self.notifier.notify_admin(
                f"ℹ️ New member <@{uid}> (`{target.username}`) joined but I couldn't "
                "DM their invite (DMs closed). They can run `/invite` once DMs are open."
            )
            return OperationResult(
                ok=False, summary="Auto-invite failed (DMs closed)", user_facing=""
            )
        except ApiError as exc:
            log.warning("auto-invite failed for %s (%s): %s", uid, target.username, exc)
            await self.notifier.notify_admin(
                f"⚠️ Auto-invite for new member <@{uid}> (`{target.username}`) failed: {exc}"
            )
            return OperationResult(ok=False, summary="Auto-invite failed", user_facing="")
        except Exception as exc:
            log.exception("auto-invite failed for %s (%s)", uid, target.username)
            await self.notifier.notify_admin(
                f"⚠️ Auto-invite for new member <@{uid}> (`{target.username}`) failed: {exc}"
            )
            return OperationResult(ok=False, summary="Auto-invite failed", user_facing="")

    async def on_member_leave(self, target: TargetUser) -> None:
        await self.webhooks.emit(
            "member.left",
            {
                "discord": discord_payload(target),
                "guild_id": str(self.settings.guild_id or ""),
            },
        )

    async def on_member_role_lost(
        self,
        target: TargetUser,
        removed_roles: Sequence[int],
        remaining_roles: Sequence[int],
    ) -> None:
        if not self.settings.watch_role_ids:
            return
        if not (set(removed_roles) & set(self.settings.watch_role_ids)):
            return
        await self.webhooks.emit(
            "member.role_lost",
            {
                "discord": discord_payload(target),
                "removed_roles": [str(role) for role in removed_roles],
                "remaining_roles": [str(role) for role in remaining_roles],
            },
        )
