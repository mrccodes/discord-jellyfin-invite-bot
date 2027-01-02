"""Access lifecycle service: kick, suspend/unsuspend, guestpass, unblock and reconciliation."""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Any

from ..clients.http import ApiError
from ..clients.jellyfin import JellyfinClient
from ..clients.questorr import QuestorrClient
from ..clients.seerr import SeerrClient
from ..clients.wizarr import WizarrClient
from ..clock import Clock
from ..config import Settings
from ..duration import format_duration
from ..i18n import translate
from ..models import (
    DmFailed,
    OperationResult,
    StepResult,
    TargetUser,
)
from ..notifications import Notifier
from ..state import Repository
from . import discord_payload, user_locale
from .onboarding import OnboardingService
from .webhooks import WebhookService

log = logging.getLogger("usherr.services.access")

_USED_BY_OBJ_RE = re.compile(r"^<User (\d+)>$")


def _step(name: str, ok: bool = True, detail: str = "", skipped: bool = False) -> StepResult:
    return StepResult(name=name, ok=ok, detail=detail, skipped=skipped)


def _discord_from_row(discord_id: str, user_row: dict[str, Any] | None) -> dict[str, Any]:
    username = str((user_row or {}).get("discord_username") or "")
    display_name = str((user_row or {}).get("discord_display_name") or username)
    return {
        "id": str(discord_id),
        "username": username,
        "display_name": display_name,
        "roles": [],
    }


def _parse_wizarr_user_id(*values: Any) -> int | None:
    for value in values:
        if not isinstance(value, str):
            continue
        match = _USED_BY_OBJ_RE.match(value.strip())
        if match:
            return int(match.group(1))
    return None


class AccessService:
    """Admin lifecycle operations and their scheduled maintenance."""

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
        onboarding: OnboardingService,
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
        self.onboarding = onboarding

    # ---- shared helpers ----

    def _discord_data(self, target: TargetUser) -> dict[str, Any]:
        return discord_payload(target)

    async def _resolve_jellyfin_id(
        self, user_row: dict[str, Any] | None, target: TargetUser
    ) -> str | None:
        if user_row and user_row.get("jellyfin_user_id"):
            return str(user_row["jellyfin_user_id"])
        lookup = (user_row or {}).get("jellyfin_username") or target.username
        jf = await self.jellyfin.find_user(str(lookup))
        if jf and jf.get("Id") is not None:
            return str(jf["Id"])
        return None

    async def _send_dm(self, discord_id: str, text: str) -> bool:
        try:
            return await self.notifier.send_dm(discord_id, text)
        except Exception:
            log.exception("could not DM discord user %s", discord_id)
            return False

    async def _notify_admin(self, text: str) -> None:
        try:
            await self.notifier.notify_admin(text)
        except Exception:
            log.exception("could not notify admin channel")

    async def _cancel_pending_invitation(self, inv: dict[str, Any] | None) -> None:
        if inv is None or inv.get("status") != "pending":
            return
        old_wizarr_id = inv.get("wizarr_invite_id")
        if old_wizarr_id is not None:
            try:
                await self.wizarr.delete_invitation(old_wizarr_id)
            except ApiError as exc:
                if exc.status != 404:
                    log.warning(
                        "could not delete pending Wizarr invitation %s: %s",
                        old_wizarr_id,
                        exc,
                    )
                    return
            except Exception as exc:
                log.warning(
                    "could not delete pending Wizarr invitation %s: %s",
                    old_wizarr_id,
                    exc,
                )
                return
        await self.repo.update_invitation_by_id(inv["id"], status="deleted")

    # ---- /kick ----

    async def kick(
        self,
        target: TargetUser,
        *,
        reason: str = "",
        confirm: bool = False,
        actor: str = "",
        locale: str | None = None,
    ) -> OperationResult:
        reply_locale = locale or self.settings.discord_locale
        fallback_locale = self.settings.discord_locale
        if not confirm:
            return OperationResult(
                ok=True,
                summary=translate(
                    "bot.access.kick.preview_summary",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.access.kick.preview",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
            )

        uid = str(target.discord_id)
        user = await self.repo.get_user(uid)
        inv = await self.repo.get_invitation(uid)
        steps: list[StepResult] = []
        jf_id: str | None = None
        if user and user.get("jellyfin_user_id"):
            jf_id = str(user["jellyfin_user_id"])

        # 1. Blocklist before the Discord kick so a rejoin cannot race auto-invite.
        try:
            await self.repo.add_blocklist(
                discord_user_id=uid,
                username=target.username,
                reason=reason,
                added_by=actor,
                added_at=self.clock.iso(),
            )
        except Exception as exc:
            log.exception("kick: blocklist step failed for %s", uid)
            steps.append(_step("blocklist", False, f"{type(exc).__name__}: {exc}"))
            summary = translate(
                "bot.access.kick.aborted",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                username=target.username,
            )
            result = OperationResult(
                ok=False,
                summary=summary,
                steps=tuple(steps),
                user_facing=summary,
            )
            admin_summary = translate(
                "bot.access.kick.aborted",
                locale=fallback_locale,
                fallback_locale=fallback_locale,
                username=target.username,
            )
            admin_result = OperationResult(ok=False, summary=admin_summary, steps=tuple(steps))
            await self._notify_admin(
                translate(
                    "bot.access.admin.kick_report",
                    locale=fallback_locale,
                    fallback_locale=fallback_locale,
                    report=admin_result.format_report(locale=fallback_locale),
                )
            )
            return result
        steps.append(_step("blocklist", True))
        try:
            await self.webhooks.emit(
                "user.blocklisted",
                {
                    "discord": self._discord_data(target),
                    "reason": reason,
                    "by": actor,
                },
            )
        except Exception:
            log.exception("kick: could not emit user.blocklisted for %s", uid)

        # 2. Delete any pending Wizarr invitation.
        try:
            if inv is not None and inv.get("status") == "pending":
                if inv.get("wizarr_invite_id") is not None:
                    try:
                        await self.wizarr.delete_invitation(inv["wizarr_invite_id"])
                    except ApiError as exc:
                        if exc.status != 404:
                            raise
                await self.repo.update_invitation_by_id(inv["id"], status="deleted")
                steps.append(
                    _step(
                        "wizarr_invitation",
                        True,
                        translate(
                            "bot.access.step.invitation_deleted",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                    )
                )
            else:
                steps.append(
                    _step(
                        "wizarr_invitation",
                        True,
                        translate(
                            "bot.access.step.invitation_none",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                        skipped=True,
                    )
                )
        except ApiError as exc:
            steps.append(_step("wizarr_invitation", False, str(exc)))
        except Exception as exc:
            steps.append(_step("wizarr_invitation", False, f"{type(exc).__name__}: {exc}"))

        # 3. Jellyfin user deletion.
        try:
            if not jf_id:
                jf = await self.jellyfin.find_user(
                    str((user or {}).get("jellyfin_username") or target.username)
                )
                if jf and jf.get("Id") is not None:
                    jf_id = str(jf["Id"])
            if not jf_id:
                steps.append(
                    _step(
                        "jellyfin",
                        True,
                        translate(
                            "bot.access.step.jellyfin_none",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                        skipped=True,
                    )
                )
            else:
                try:
                    await self.jellyfin.delete_user(jf_id)
                    steps.append(
                        _step(
                            "jellyfin",
                            True,
                            translate(
                                "bot.access.step.user_deleted",
                                locale=reply_locale,
                                fallback_locale=fallback_locale,
                                id=jf_id,
                            ),
                        )
                    )
                except ApiError as exc:
                    if exc.status == 404:
                        steps.append(
                            _step(
                                "jellyfin",
                                True,
                                translate(
                                    "bot.access.step.already_gone",
                                    locale=reply_locale,
                                    fallback_locale=fallback_locale,
                                ),
                            )
                        )
                    else:
                        steps.append(_step("jellyfin", False, str(exc)))
        except Exception as exc:
            steps.append(_step("jellyfin", False, f"{type(exc).__name__}: {exc}"))

        # 4. Seerr user deletion (optional).
        if not self.settings.kick_delete_seerr:
            steps.append(
                _step(
                    "seerr",
                    True,
                    translate(
                        "bot.access.step.seerr_disabled",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    skipped=True,
                )
            )
        else:
            try:
                seerr_id: str | None = None
                if user and user.get("seerr_user_id"):
                    seerr_id = str(user["seerr_user_id"])
                if not seerr_id:
                    candidates: list[str] = []
                    if jf_id:
                        candidates.append(jf_id)
                    if user and user.get("jellyfin_username"):
                        candidates.append(str(user["jellyfin_username"]))
                    candidates.append(target.username)
                    for candidate in candidates:
                        try:
                            found = await self.seerr.find_user(candidate)
                        except ApiError as exc:
                            if exc.status == 404:
                                continue
                            raise
                        if found and found.get("id") is not None:
                            seerr_id = str(found["id"])
                            break
                if not seerr_id:
                    steps.append(
                        _step(
                            "seerr",
                            True,
                            translate(
                                "bot.access.step.seerr_none",
                                locale=reply_locale,
                                fallback_locale=fallback_locale,
                            ),
                            skipped=True,
                        )
                    )
                else:
                    try:
                        await self.seerr.delete_user(seerr_id)
                        steps.append(
                            _step(
                                "seerr",
                                True,
                                translate(
                                    "bot.access.step.user_deleted",
                                    locale=reply_locale,
                                    fallback_locale=fallback_locale,
                                    id=seerr_id,
                                ),
                            )
                        )
                    except ApiError as exc:
                        if exc.status == 404:
                            steps.append(
                                _step(
                                    "seerr",
                                    True,
                                    translate(
                                        "bot.access.step.already_gone",
                                        locale=reply_locale,
                                        fallback_locale=fallback_locale,
                                    ),
                                )
                            )
                        else:
                            steps.append(_step("seerr", False, str(exc)))
            except Exception as exc:
                steps.append(_step("seerr", False, f"{type(exc).__name__}: {exc}"))

        # 5. Questorr mapping deletion.
        try:
            try:
                await self.questorr.delete_mapping(uid)
                steps.append(
                    _step(
                        "questorr",
                        True,
                        translate(
                            "bot.access.step.mapping_deleted",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                    )
                )
            except ApiError as exc:
                if exc.status == 404:
                    steps.append(
                        _step(
                            "questorr",
                            True,
                            translate(
                                "bot.access.step.already_gone",
                                locale=reply_locale,
                                fallback_locale=fallback_locale,
                            ),
                        )
                    )
                else:
                    steps.append(_step("questorr", False, str(exc)))
        except Exception as exc:
            steps.append(_step("questorr", False, f"{type(exc).__name__}: {exc}"))

        # 6. Best-effort Wizarr user cleanup.
        wizarr_user_id = _parse_wizarr_user_id(
            inv.get("used_by") if inv else None,
            (user or {}).get("jellyfin_username"),
        )
        if wizarr_user_id is None:
            steps.append(
                _step(
                    "wizarr_user",
                    True,
                    translate(
                        "bot.access.step.not_resolvable",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    skipped=True,
                )
            )
        else:
            try:
                await self.wizarr.delete_user(wizarr_user_id)
                steps.append(
                    _step(
                        "wizarr_user",
                        True,
                        translate(
                            "bot.access.step.user_deleted",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                            id=wizarr_user_id,
                        ),
                    )
                )
            except ApiError as exc:
                if exc.status == 404:
                    steps.append(
                        _step(
                            "wizarr_user",
                            True,
                            translate(
                                "bot.access.step.already_gone",
                                locale=reply_locale,
                                fallback_locale=fallback_locale,
                            ),
                        )
                    )
                else:
                    log.warning("kick: Wizarr user cleanup failed for %s: %s", uid, exc)
                    steps.append(
                        _step(
                            "wizarr_user",
                            True,
                            translate(
                                "bot.access.step.skipped_error",
                                locale=reply_locale,
                                fallback_locale=fallback_locale,
                                error=exc,
                            ),
                            skipped=True,
                        )
                    )
            except Exception as exc:
                log.warning("kick: Wizarr user cleanup failed for %s: %s", uid, exc)
                steps.append(
                    _step(
                        "wizarr_user",
                        True,
                        translate(
                            "bot.access.step.skipped_error",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                            error=exc,
                        ),
                        skipped=True,
                    )
                )

        # 7. Discord kick.
        try:
            kicked = await self.notifier.kick_member(uid, reason=reason)
            if kicked:
                steps.append(_step("discord", True))
            else:
                steps.append(
                    _step(
                        "discord",
                        False,
                        translate(
                            "bot.access.step.discord_kick_failed",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                    )
                )
        except Exception as exc:
            steps.append(_step("discord", False, f"{type(exc).__name__}: {exc}"))

        # 8. State updates (cancel open guestpass/suspension, mark kicked).
        now_iso = self.clock.iso()
        try:
            await self.repo.cancel_guestpasses_for_user(uid, now_iso)
            await self.repo.mark_invitations_deleted(uid)
            susp = await self.repo.get_active_suspension(uid)
            if susp is not None:
                await self.repo.end_suspension_if_active(
                    susp["id"], status="cancelled", ended_at=now_iso
                )
            await self.repo.upsert_user(
                discord_user_id=uid,
                discord_username=target.username,
                discord_display_name=target.display_name,
                status="kicked",
                kicked_at=now_iso,
                kicked_by=actor,
                kick_reason=reason,
            )
            steps.append(_step("state", True))
        except Exception as exc:
            log.exception("kick: state step failed for %s", uid)
            steps.append(_step("state", False, f"{type(exc).__name__}: {exc}"))

        steps_payload = [
            {"name": step.name, "ok": step.ok, "detail": step.detail} for step in steps
        ]
        try:
            await self.webhooks.emit(
                "user.kicked",
                {
                    "discord": self._discord_data(target),
                    "reason": reason,
                    "steps": steps_payload,
                },
            )
        except Exception:
            log.exception("kick: could not emit user.kicked for %s", uid)

        all_ok = all(step.ok for step in steps)
        if all_ok:
            summary = translate(
                "bot.access.kick.completed",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                username=target.username,
            )
            admin_summary = translate(
                "bot.access.kick.completed",
                locale=fallback_locale,
                fallback_locale=fallback_locale,
                username=target.username,
            )
        else:
            summary = translate(
                "bot.access.kick.completed_with_issues",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                username=target.username,
            )
            admin_summary = translate(
                "bot.access.kick.completed_with_issues",
                locale=fallback_locale,
                fallback_locale=fallback_locale,
                username=target.username,
            )
        result = OperationResult(
            ok=all_ok,
            summary=summary,
            steps=tuple(steps),
            user_facing=summary,
        )
        admin_result = OperationResult(ok=all_ok, summary=admin_summary, steps=tuple(steps))
        await self._notify_admin(
            translate(
                "bot.access.admin.kick_report",
                locale=fallback_locale,
                fallback_locale=fallback_locale,
                report=admin_result.format_report(locale=fallback_locale),
            )
        )
        return result

    # ---- /suspend & /unsuspend ----

    async def suspend(
        self,
        target: TargetUser,
        duration: timedelta,
        *,
        reason: str = "",
        actor: str = "",
        locale: str | None = None,
    ) -> OperationResult:
        reply_locale = locale or self.settings.discord_locale
        admin_locale = self.settings.discord_locale
        fallback_locale = self.settings.discord_locale
        uid = str(target.discord_id)
        user = await self.repo.get_user(uid)
        try:
            jf_id = await self._resolve_jellyfin_id(user, target)
        except ApiError as exc:
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.common.could_not_resolve_jellyfin",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.common.jellyfin_query_failed",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                    error=exc,
                ),
            )
        if not jf_id:
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.common.no_jellyfin_summary",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.access.suspend.no_jellyfin",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
            )

        ends_at = (self.clock.now() + duration).isoformat(timespec="seconds")
        existing = await self.repo.get_active_suspension(uid)
        if existing is not None:
            update_fields: dict[str, Any] = {
                "discord_user_id": uid,
                "jellyfin_user_id": jf_id,
                "ends_at": ends_at,
            }
            if reason:
                update_fields["reason"] = reason
            if actor:
                update_fields["created_by"] = actor
            await self.repo.upsert_active_suspension(**update_fields)
            await self.reconcile_access(uid)
            detail = translate(
                "bot.access.step.suspension_updated",
                locale=reply_locale,
                fallback_locale=fallback_locale,
            )
        else:
            try:
                policy = await self.jellyfin.get_policy(jf_id)
            except ApiError as exc:
                if exc.status == 404:
                    return OperationResult(
                        ok=False,
                        summary=translate(
                            "bot.common.no_jellyfin_summary",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                        user_facing=translate(
                            "bot.access.suspend.no_jellyfin",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                    )
                if exc.status == 403:
                    return OperationResult(
                        ok=False,
                        summary=translate(
                            "bot.access.suspend.policy_access_denied_summary",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                        user_facing=translate(
                            "bot.access.suspend.policy_access_denied",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                    )
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.access.suspend.policy_read_failed_summary",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.access.suspend.policy_read_failed",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                        error=exc,
                    ),
                )
            if policy.get("IsDisabled"):
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.access.suspend.already_disabled_summary",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.access.suspend.already_disabled",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                )
            updated = dict(policy)
            updated["IsDisabled"] = True
            try:
                await self.jellyfin.update_policy(jf_id, updated)
            except ApiError as exc:
                if exc.status == 403:
                    return OperationResult(
                        ok=False,
                        summary=translate(
                            "bot.access.suspend.policy_update_denied_summary",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                        user_facing=translate(
                            "bot.access.suspend.policy_update_denied",
                            locale=reply_locale,
                            fallback_locale=fallback_locale,
                        ),
                    )
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.access.suspend.policy_update_failed_summary",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.access.suspend.policy_update_failed",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                        error=exc,
                    ),
                )
            await self.repo.upsert_active_suspension(
                discord_user_id=uid,
                jellyfin_user_id=jf_id,
                starts_at=self.clock.iso(),
                ends_at=ends_at,
                reason=reason,
                created_by=actor,
                original_disabled=False,
            )
            detail = translate(
                "bot.access.step.account_disabled",
                locale=reply_locale,
                fallback_locale=fallback_locale,
            )

        target_locale = await user_locale(self.repo, self.settings, uid)
        if reason:
            dm_text = translate(
                "bot.access.dm.suspended_reason",
                locale=target_locale,
                fallback_locale=fallback_locale,
                until=ends_at,
                reason=reason,
            )
        else:
            dm_text = translate(
                "bot.access.dm.suspended",
                locale=target_locale,
                fallback_locale=fallback_locale,
                until=ends_at,
            )
        await self._send_dm(uid, dm_text)
        if reason:
            admin_text = translate(
                "bot.access.admin.suspended_reason",
                locale=admin_locale,
                fallback_locale=fallback_locale,
                uid=uid,
                username=target.username,
                until=ends_at,
                reason=reason,
            )
        else:
            admin_text = translate(
                "bot.access.admin.suspended",
                locale=admin_locale,
                fallback_locale=fallback_locale,
                uid=uid,
                username=target.username,
                until=ends_at,
            )
        await self._notify_admin(admin_text)
        await self.webhooks.emit(
            "user.suspended",
            {
                "discord": self._discord_data(target),
                "jellyfin_user_id": jf_id,
                "until": ends_at,
                "reason": reason,
            },
        )
        summary = translate(
            "bot.access.suspend.summary",
            locale=reply_locale,
            fallback_locale=fallback_locale,
            username=target.username,
            until=ends_at,
        )
        return OperationResult(
            ok=True,
            summary=summary,
            steps=(_step("jellyfin", True, detail),),
            user_facing=summary,
        )

    async def unsuspend(
        self,
        target: TargetUser,
        *,
        actor: str = "",
        status: str = "cancelled",
        locale: str | None = None,
    ) -> OperationResult:
        reply_locale = locale or self.settings.discord_locale
        admin_locale = self.settings.discord_locale
        fallback_locale = self.settings.discord_locale
        uid = str(target.discord_id)
        susp = await self.repo.get_active_suspension(uid)
        if susp is None:
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.access.unsuspend.none_summary",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.access.unsuspend.none",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
            )
        ended_at = self.clock.iso()
        ended = await self.repo.end_suspension_if_active(
            susp["id"], ended_at=ended_at, status=status
        )
        if not ended:
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.access.unsuspend.already_ended_summary",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.access.unsuspend.already_ended",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
            )
        await self.reconcile_access(uid)
        target_locale = await user_locale(self.repo, self.settings, uid)
        await self._send_dm(
            uid,
            translate(
                "bot.access.dm.restored",
                locale=target_locale,
                fallback_locale=fallback_locale,
            ),
        )
        await self._notify_admin(
            translate(
                "bot.access.admin.unsuspended",
                locale=admin_locale,
                fallback_locale=fallback_locale,
                uid=uid,
                username=target.username,
            )
        )
        await self.webhooks.emit(
            "user.unsuspended",
            {
                "discord": self._discord_data(target),
                "jellyfin_user_id": susp.get("jellyfin_user_id"),
                "until": susp.get("ends_at") or ended_at,
                "reason": susp.get("reason") or "",
            },
        )
        summary = translate(
            "bot.access.unsuspend.summary",
            locale=reply_locale,
            fallback_locale=fallback_locale,
            username=target.username,
        )
        return OperationResult(ok=True, summary=summary, user_facing=summary)

    # ---- /guestpass ----

    async def guestpass(
        self,
        target: TargetUser,
        duration: timedelta,
        *,
        reason: str = "",
        actor: str = "",
        locale: str | None = None,
    ) -> OperationResult:
        reply_locale = locale or self.settings.discord_locale
        admin_locale = self.settings.discord_locale
        fallback_locale = self.settings.discord_locale
        uid = str(target.discord_id)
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
        user = await self.repo.get_user(uid)
        user_status = str((user or {}).get("status") or "")
        if user_status in ("kicked", "guestpass_expired"):
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.access.guestpass.reinvite_summary",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.access.guestpass.reinvite",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                    username=target.username,
                ),
            )
        try:
            jf_id = await self._resolve_jellyfin_id(user, target)
        except ApiError as exc:
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.common.could_not_resolve_jellyfin",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.common.jellyfin_query_failed",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                    error=exc,
                ),
            )
        if jf_id is None and user is not None and user.get("status") == "mapped":
            return OperationResult(
                ok=False,
                summary=translate(
                    "bot.common.no_jellyfin_summary",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.access.guestpass.no_jellyfin",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
            )
        seconds = int(duration.total_seconds())
        expires_at = (self.clock.now() + duration).isoformat(timespec="seconds")
        action = self.settings.guestpass_expiry_action
        inv = await self.repo.get_invitation(uid)

        if jf_id is None:
            try:
                result, _relay = await self.onboarding.issue_invite(
                    target,
                    source="guestpass",
                    guestpass_duration=duration,
                    replace_invitation=inv,
                    locale=reply_locale,
                )
            except DmFailed:
                raise
            except ApiError as exc:
                log.error("guestpass: invite creation failed for %s: %s", uid, exc)
                await self._notify_admin(
                    translate(
                        "bot.access.admin.guestpass_failed",
                        locale=admin_locale,
                        fallback_locale=fallback_locale,
                        uid=uid,
                        error=exc,
                    )
                )
                return OperationResult(
                    ok=False,
                    summary=translate(
                        "bot.access.guestpass.invite_failed_summary",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                    user_facing=translate(
                        "bot.access.guestpass.invite_failed",
                        locale=reply_locale,
                        fallback_locale=fallback_locale,
                    ),
                )
            if not result.ok:
                return result
            await self.repo.upsert_active_guestpass(
                discord_user_id=uid,
                duration_seconds=seconds,
                expires_at=None,
                action=action,
                status="pending_redemption",
                created_by=actor,
                created_at=self.clock.iso(),
            )
            await self.webhooks.emit(
                "user.guestpass.granted",
                {
                    "discord": self._discord_data(target),
                    "jellyfin_user_id": None,
                    "expires_at": None,
                    "action": action,
                    "duration_seconds": seconds,
                },
            )
            summary = translate(
                "bot.access.guestpass.invite_sent_summary",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                username=target.username,
            )
            user_facing = translate(
                "bot.access.guestpass.invite_sent",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                username=target.username,
                duration=format_duration(duration, locale=reply_locale),
            )
            return OperationResult(ok=True, summary=summary, user_facing=user_facing)

        await self._cancel_pending_invitation(inv)
        await self.repo.upsert_active_guestpass(
            discord_user_id=uid,
            jellyfin_user_id=jf_id,
            duration_seconds=seconds,
            expires_at=expires_at,
            action=action,
            status="active",
            created_by=actor,
            created_at=self.clock.iso(),
        )
        await self.repo.upsert_user(discord_user_id=uid, jellyfin_user_id=jf_id)
        await self.reconcile_access(uid)
        wizarr_user_id = _parse_wizarr_user_id(
            inv.get("used_by") if inv else None,
            (user or {}).get("jellyfin_username") if user else None,
        )
        if wizarr_user_id is not None:
            try:
                await self.wizarr.update_user_expiry(wizarr_user_id, expires_at)
            except Exception as exc:
                log.warning("guestpass: Wizarr update-expiry failed for %s: %s", uid, exc)
        target_locale = await user_locale(self.repo, self.settings, uid)
        greeting = target.display_name or target.username
        if reason:
            dm_text = translate(
                "bot.access.dm.guestpass_active_reason",
                locale=target_locale,
                fallback_locale=fallback_locale,
                greeting=greeting,
                expires_at=expires_at,
                reason=reason,
            )
        else:
            dm_text = translate(
                "bot.access.dm.guestpass_active",
                locale=target_locale,
                fallback_locale=fallback_locale,
                greeting=greeting,
                expires_at=expires_at,
            )
        await self._send_dm(uid, dm_text)
        admin_duration = format_duration(duration, locale=admin_locale)
        if reason:
            admin_text = translate(
                "bot.access.admin.guestpass_reason",
                locale=admin_locale,
                fallback_locale=fallback_locale,
                uid=uid,
                username=target.username,
                expires_at=expires_at,
                duration=admin_duration,
                action=action,
                reason=reason,
            )
        else:
            admin_text = translate(
                "bot.access.admin.guestpass",
                locale=admin_locale,
                fallback_locale=fallback_locale,
                uid=uid,
                username=target.username,
                expires_at=expires_at,
                duration=admin_duration,
                action=action,
            )
        await self._notify_admin(admin_text)
        await self.webhooks.emit(
            "user.guestpass.granted",
            {
                "discord": self._discord_data(target),
                "jellyfin_user_id": jf_id,
                "expires_at": expires_at,
                "action": action,
            },
        )
        summary = translate(
            "bot.access.guestpass.granted_summary",
            locale=reply_locale,
            fallback_locale=fallback_locale,
            username=target.username,
            until=expires_at,
        )
        return OperationResult(ok=True, summary=summary, user_facing=summary)

    # ---- /unblock ----

    async def unblock(
        self,
        target: TargetUser,
        *,
        actor: str = "",
        locale: str | None = None,
    ) -> OperationResult:
        reply_locale = locale or self.settings.discord_locale
        admin_locale = self.settings.discord_locale
        fallback_locale = self.settings.discord_locale
        uid = str(target.discord_id)
        removed = await self.repo.remove_blocklist(uid)
        if not removed:
            return OperationResult(
                ok=True,
                summary=translate(
                    "bot.access.unblock.not_blocklisted_summary",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
                user_facing=translate(
                    "bot.access.unblock.not_blocklisted",
                    locale=reply_locale,
                    fallback_locale=fallback_locale,
                ),
            )
        await self.webhooks.emit(
            "user.unblocked",
            {"discord": self._discord_data(target), "reason": "", "by": actor},
        )
        await self._notify_admin(
            translate(
                "bot.access.admin.unblocked",
                locale=admin_locale,
                fallback_locale=fallback_locale,
                uid=uid,
                username=target.username,
                actor=actor,
            )
        )
        summary = translate(
            "bot.access.unblock.summary",
            locale=reply_locale,
            fallback_locale=fallback_locale,
            username=target.username,
        )
        return OperationResult(
            ok=True,
            summary=summary,
            user_facing=translate(
                "bot.access.unblock.done",
                locale=reply_locale,
                fallback_locale=fallback_locale,
                username=target.username,
            ),
        )

    # ---- reconciliation & maintenance ----

    async def reconcile_access(self, discord_id: str) -> None:
        uid = str(discord_id)
        user = await self.repo.get_user(uid)
        if not user or user.get("status") == "kicked" or not user.get("jellyfin_user_id"):
            return
        jf_id = str(user["jellyfin_user_id"])
        susp = await self.repo.get_active_suspension(uid)
        gp = await self.repo.get_latest_guestpass(uid)
        desired_disabled = bool(susp) or bool(
            gp and gp.get("status") == "expired" and gp.get("action") == "disable"
        )
        try:
            policy = await self.jellyfin.get_policy(jf_id)
        except ApiError as exc:
            if exc.status == 404:
                return
            if exc.status == 403:
                log.warning("reconcile: Jellyfin denied policy access for %s: %s", uid, exc)
                await self._notify_admin(
                    translate(
                        "bot.access.admin.reconcile_check_failed",
                        locale=self.settings.discord_locale,
                        fallback_locale=self.settings.discord_locale,
                        uid=uid,
                        error=exc,
                    )
                )
                return
            log.warning("reconcile: Jellyfin policy read failed for %s: %s", uid, exc)
            return
        except Exception as exc:
            log.warning("reconcile: Jellyfin policy read failed for %s: %s", uid, exc)
            return
        if bool(policy.get("IsDisabled")) == desired_disabled:
            return
        updated = dict(policy)
        updated["IsDisabled"] = desired_disabled
        try:
            await self.jellyfin.update_policy(jf_id, updated)
        except ApiError as exc:
            if exc.status == 404:
                return
            if exc.status == 403:
                log.warning("reconcile: Jellyfin denied policy update for %s: %s", uid, exc)
                await self._notify_admin(
                    translate(
                        "bot.access.admin.reconcile_update_failed",
                        locale=self.settings.discord_locale,
                        fallback_locale=self.settings.discord_locale,
                        uid=uid,
                        error=exc,
                    )
                )
                return
            log.warning("reconcile: Jellyfin policy update failed for %s: %s", uid, exc)
        except Exception as exc:
            log.warning("reconcile: Jellyfin policy update failed for %s: %s", uid, exc)

    async def run_maintenance(self) -> None:
        now_iso = self.clock.iso()

        for susp in await self.repo.list_active_suspensions():
            ends_at = susp.get("ends_at")
            if not ends_at or str(ends_at) > now_iso:
                continue
            uid = str(susp["discord_user_id"])
            ended = await self.repo.end_suspension_if_due(
                susp["id"], ended_at=now_iso, max_ends_at=now_iso
            )
            if not ended:
                continue
            user = await self.repo.get_user(uid)
            await self.reconcile_access(uid)
            if user is None or user.get("status") != "kicked":
                target_locale = await user_locale(self.repo, self.settings, uid)
                await self._send_dm(
                    uid,
                    translate(
                        "bot.access.dm.restored",
                        locale=target_locale,
                        fallback_locale=self.settings.discord_locale,
                    ),
                )
            await self._notify_admin(
                translate(
                    "bot.access.admin.suspension_ended",
                    locale=self.settings.discord_locale,
                    fallback_locale=self.settings.discord_locale,
                    uid=uid,
                )
            )
            await self.webhooks.emit(
                "user.unsuspended",
                {
                    "discord": _discord_from_row(uid, user),
                    "jellyfin_user_id": susp.get("jellyfin_user_id"),
                    "until": ends_at,
                    "reason": susp.get("reason") or "",
                },
            )

        for gp in await self.repo.list_active_guestpasses():
            if gp.get("status") != "active":
                continue
            expires_at = gp.get("expires_at")
            if not expires_at or str(expires_at) > now_iso:
                continue
            uid = str(gp["discord_user_id"])
            finished = await self.repo.finish_guestpass_if_due(
                gp["id"], ended_at=now_iso, max_expires_at=now_iso
            )
            if not finished:
                continue
            action = str(gp.get("action") or "disable")
            user = await self.repo.get_user(uid)
            target_locale = await user_locale(self.repo, self.settings, uid)
            admin_locale = self.settings.discord_locale
            fallback_locale = self.settings.discord_locale
            jf_id = gp.get("jellyfin_user_id") or (user or {}).get("jellyfin_user_id")
            jf_id_str = str(jf_id) if jf_id is not None else None
            discord = _discord_from_row(uid, user)
            if action == "disable":
                await self.reconcile_access(uid)
                dm_text = translate(
                    "bot.access.dm.guestpass_expired_disabled",
                    locale=target_locale,
                    fallback_locale=fallback_locale,
                )
                notice = translate(
                    "bot.access.admin.guestpass_expired_disabled",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                    uid=uid,
                )
            else:
                if jf_id_str:
                    try:
                        await self.jellyfin.delete_user(jf_id_str)
                    except ApiError as exc:
                        if exc.status != 404:
                            log.warning(
                                "guestpass expiry: Jellyfin delete failed for %s: %s",
                                uid,
                                exc,
                            )
                    except Exception as exc:
                        log.warning(
                            "guestpass expiry: Jellyfin delete failed for %s: %s",
                            uid,
                            exc,
                        )
                seerr_id = (user or {}).get("seerr_user_id")
                if not seerr_id and jf_id_str:
                    try:
                        found = await self.seerr.find_user(jf_id_str)
                    except Exception:
                        found = None
                    if found and found.get("id") is not None:
                        seerr_id = found["id"]
                if seerr_id is not None:
                    try:
                        await self.seerr.delete_user(str(seerr_id))
                    except ApiError as exc:
                        if exc.status != 404:
                            log.warning(
                                "guestpass expiry: Seerr delete failed for %s: %s",
                                uid,
                                exc,
                            )
                    except Exception as exc:
                        log.warning("guestpass expiry: Seerr delete failed for %s: %s", uid, exc)
                try:
                    await self.questorr.delete_mapping(uid)
                except ApiError as exc:
                    if exc.status != 404:
                        log.warning(
                            "guestpass expiry: Questorr delete failed for %s: %s",
                            uid,
                            exc,
                        )
                except Exception as exc:
                    log.warning("guestpass expiry: Questorr delete failed for %s: %s", uid, exc)
                await self.repo.upsert_user(
                    discord_user_id=uid,
                    status="guestpass_expired",
                    jellyfin_user_id=None,
                    seerr_user_id=None,
                )
                await self.repo.mark_invitations_deleted(uid)
                dm_text = translate(
                    "bot.access.dm.guestpass_expired_removed",
                    locale=target_locale,
                    fallback_locale=fallback_locale,
                )
                notice = translate(
                    "bot.access.admin.guestpass_expired_deleted",
                    locale=admin_locale,
                    fallback_locale=fallback_locale,
                    uid=uid,
                )
            await self._send_dm(uid, dm_text)
            await self._notify_admin(notice)
            await self.webhooks.emit(
                "user.guestpass.expired",
                {
                    "discord": discord,
                    "jellyfin_user_id": jf_id_str,
                    "expires_at": expires_at,
                    "action": action,
                },
            )
