"""Membership service: join/leave/role-change webhook and auto-invite logic."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from ..clients.http import ApiError
from ..clock import Clock
from ..config import Settings
from ..i18n import translate
from ..models import DmFailed, OperationResult, TargetUser
from ..notifications import Notifier
from ..state import Repository
from . import discord_payload, user_locale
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
        admin_locale = self.settings.discord_locale
        fallback_locale = self.settings.discord_locale
        uid = str(target.discord_id)
        if target.is_bot or (self.settings.guild_id and not target.in_guild):
            return OperationResult(
                ok=True,
                summary=translate(
                    "bot.membership.summary.ignored_join",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing="",
            )

        await self.webhooks.emit(
            "member.joined",
            {
                "discord": discord_payload(target),
                "guild_id": str(self.settings.guild_id or ""),
            },
        )

        if self.settings.onboarding_role_id:
            try:
                await self.notifier.grant_default_role(uid)
            except Exception:
                log.exception("default role assignment failed for %s", uid)

        if await self.repo.is_blocklisted(uid):
            await self.notifier.notify_admin(
                translate(
                    "bot.membership.admin.blocklisted_rejoin",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                    uid=uid,
                    username=target.username,
                )
            )
            return OperationResult(
                ok=True,
                summary=translate(
                    "bot.membership.summary.blocklisted_rejoin",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing="",
            )

        if not self.settings.auto_invite:
            return OperationResult(
                ok=True,
                summary=translate(
                    "bot.membership.summary.auto_invite_disabled",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing="",
            )

        user = await self.repo.get_user(uid)
        inv = await self.repo.get_invitation(uid)
        user_status = str((user or {}).get("status") or "")
        inv_status = str((inv or {}).get("status") or "")
        if user_status == "mapped":
            return OperationResult(
                ok=True,
                summary=translate(
                    "bot.membership.summary.already_mapped",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing="",
            )
        if user_status == "used":
            return OperationResult(
                ok=True,
                summary=translate(
                    "bot.membership.summary.invite_used",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing="",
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
                        target_locale = await user_locale(self.repo, self.settings, uid)
                        text = self.onboarding.invite_dm_text(
                            target,
                            url,
                            expires_days=self.settings.wizarr_expires_days,
                            locale=target_locale,
                        )
                        await self.notifier.send_dm(uid, text)
                        log.info(
                            "auto-invite: re-sent pending invite to %s (%s)",
                            uid,
                            target.username,
                        )
                        return OperationResult(
                            ok=True,
                            summary=translate(
                                "bot.membership.summary.pending_resent",
                                locale=admin_locale,
                                fallback_locale=fallback_locale,
                            ),
                            user_facing="",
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
                        summary=translate(
                            "bot.membership.summary.invite_used",
                            locale=admin_locale,
                            fallback_locale=fallback_locale,
                        ),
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
                translate(
                    "bot.membership.admin.dm_closed",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                    uid=uid,
                    username=target.username,
                )
            )
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.membership.summary.auto_invite_failed_dm_closed",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing="",
            )
        except ApiError as exc:
            log.warning("auto-invite failed for %s (%s): %s", uid, target.username, exc)
            await self.notifier.notify_admin(
                translate(
                    "bot.membership.admin.auto_invite_failed",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                    uid=uid,
                    username=target.username,
                    error=exc,
                )
            )
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.membership.summary.auto_invite_failed",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing="",
            )
        except Exception as exc:
            log.exception("auto-invite failed for %s (%s)", uid, target.username)
            await self.notifier.notify_admin(
                translate(
                    "bot.membership.admin.auto_invite_failed",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                    uid=uid,
                    username=target.username,
                    error=exc,
                )
            )
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.membership.summary.auto_invite_failed",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing="",
            )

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
