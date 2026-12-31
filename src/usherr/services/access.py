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
from ..models import (
    DmFailed,
    OperationResult,
    StepResult,
    TargetUser,
)
from ..notifications import Notifier
from ..state import Repository
from . import discord_payload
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
    ) -> OperationResult:
        if not confirm:
            return OperationResult(
                ok=True,
                summary="Kick preview (not executed)",
                user_facing=(
                    "Preview: would blocklist, delete pending invite, remove "
                    "Jellyfin/Seerr/Questorr accounts, and kick from Discord. "
                    "Re-run with confirm: true to execute."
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
            summary = (
                f"Kick aborted for {target.username}: could not record blocklist entry; "
                "no changes were made"
            )
            result = OperationResult(
                ok=False,
                summary=summary,
                steps=tuple(steps),
                user_facing=summary,
            )
            await self._notify_admin(f"🧹 {result.format_report()}")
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
                steps.append(_step("wizarr_invitation", True, "deleted pending invitation"))
            else:
                steps.append(
                    _step("wizarr_invitation", True, "no pending invitation", skipped=True)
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
                steps.append(_step("jellyfin", True, "no Jellyfin account found", skipped=True))
            else:
                try:
                    await self.jellyfin.delete_user(jf_id)
                    steps.append(_step("jellyfin", True, f"deleted user {jf_id}"))
                except ApiError as exc:
                    if exc.status == 404:
                        steps.append(_step("jellyfin", True, "already gone"))
                    else:
                        steps.append(_step("jellyfin", False, str(exc)))
        except Exception as exc:
            steps.append(_step("jellyfin", False, f"{type(exc).__name__}: {exc}"))

        # 4. Seerr user deletion (optional).
        if not self.settings.kick_delete_seerr:
            steps.append(_step("seerr", True, "KICK_DELETE_SEERR disabled", skipped=True))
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
                    steps.append(_step("seerr", True, "no Seerr user found", skipped=True))
                else:
                    try:
                        await self.seerr.delete_user(seerr_id)
                        steps.append(_step("seerr", True, f"deleted user {seerr_id}"))
                    except ApiError as exc:
                        if exc.status == 404:
                            steps.append(_step("seerr", True, "already gone"))
                        else:
                            steps.append(_step("seerr", False, str(exc)))
            except Exception as exc:
                steps.append(_step("seerr", False, f"{type(exc).__name__}: {exc}"))

        # 5. Questorr mapping deletion.
        try:
            try:
                await self.questorr.delete_mapping(uid)
                steps.append(_step("questorr", True, "deleted mapping"))
            except ApiError as exc:
                if exc.status == 404:
                    steps.append(_step("questorr", True, "already gone"))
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
            steps.append(_step("wizarr_user", True, "not resolvable", skipped=True))
        else:
            try:
                await self.wizarr.delete_user(wizarr_user_id)
                steps.append(_step("wizarr_user", True, f"deleted user {wizarr_user_id}"))
            except ApiError as exc:
                if exc.status == 404:
                    steps.append(_step("wizarr_user", True, "already gone"))
                else:
                    log.warning("kick: Wizarr user cleanup failed for %s: %s", uid, exc)
                    steps.append(_step("wizarr_user", True, f"skipped: {exc}", skipped=True))
            except Exception as exc:
                log.warning("kick: Wizarr user cleanup failed for %s: %s", uid, exc)
                steps.append(_step("wizarr_user", True, f"skipped: {exc}", skipped=True))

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
                        "kick failed (missing permission or role hierarchy)",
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
        summary = f"Kick {'completed' if all_ok else 'completed with issues'} for {target.username}"
        result = OperationResult(
            ok=all_ok,
            summary=summary,
            steps=tuple(steps),
            user_facing=summary,
        )
        await self._notify_admin(f"🧹 {result.format_report()}")
        return result

    # ---- /suspend & /unsuspend ----

    async def suspend(
        self,
        target: TargetUser,
        duration: timedelta,
        *,
        reason: str = "",
        actor: str = "",
    ) -> OperationResult:
        uid = str(target.discord_id)
        user = await self.repo.get_user(uid)
        try:
            jf_id = await self._resolve_jellyfin_id(user, target)
        except ApiError as exc:
            return OperationResult(
                ok=False,
                summary="Could not resolve Jellyfin account",
                user_facing=f"Could not query Jellyfin: {exc}",
            )
        if not jf_id:
            return OperationResult(
                ok=False,
                summary="No Jellyfin account",
                user_facing="No Jellyfin account found for this user.",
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
            detail = "suspension updated"
        else:
            try:
                policy = await self.jellyfin.get_policy(jf_id)
            except ApiError as exc:
                if exc.status == 404:
                    return OperationResult(
                        ok=False,
                        summary="No Jellyfin account",
                        user_facing="No Jellyfin account found for this user.",
                    )
                if exc.status == 403:
                    return OperationResult(
                        ok=False,
                        summary="Jellyfin refused policy access",
                        user_facing=(
                            "Jellyfin refused access to this account's policy (403 Forbidden)."
                        ),
                    )
                return OperationResult(
                    ok=False,
                    summary="Could not read Jellyfin policy",
                    user_facing=f"Could not read Jellyfin policy: {exc}",
                )
            if policy.get("IsDisabled"):
                return OperationResult(
                    ok=False,
                    summary="Account already disabled",
                    user_facing=(
                        "Jellyfin account is already disabled outside usherr; "
                        "refusing to claim ownership."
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
                        summary="Jellyfin refused policy update",
                        user_facing=(
                            "Jellyfin refused to disable this account (403 Forbidden) — "
                            "server admins/owners cannot be disabled by usherr."
                        ),
                    )
                return OperationResult(
                    ok=False,
                    summary="Jellyfin policy update failed",
                    user_facing=f"Could not disable Jellyfin access: {exc}",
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
            detail = "account disabled in Jellyfin"

        dm_text = f"Your media server access has been suspended until {ends_at}."
        if reason:
            dm_text += f" Reason: {reason}"
        await self._send_dm(uid, dm_text)
        admin_text = f"⏸️ Suspended <@{uid}> (`{target.username}`) until {ends_at}"
        if reason:
            admin_text += f": {reason}"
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
        summary = f"Suspended {target.username} until {ends_at}"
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
    ) -> OperationResult:
        uid = str(target.discord_id)
        susp = await self.repo.get_active_suspension(uid)
        if susp is None:
            return OperationResult(
                ok=False,
                summary="No active suspension",
                user_facing="No active suspension.",
            )
        ended_at = self.clock.iso()
        ended = await self.repo.end_suspension_if_active(
            susp["id"], ended_at=ended_at, status=status
        )
        if not ended:
            return OperationResult(
                ok=False,
                summary="Suspension was already ended",
                user_facing="Suspension was already ended.",
            )
        await self.reconcile_access(uid)
        await self._send_dm(uid, "Your media server access has been restored.")
        await self._notify_admin(f"▶️ Unsuspended <@{uid}> (`{target.username}`)")
        await self.webhooks.emit(
            "user.unsuspended",
            {
                "discord": self._discord_data(target),
                "jellyfin_user_id": susp.get("jellyfin_user_id"),
                "until": susp.get("ends_at") or ended_at,
                "reason": susp.get("reason") or "",
            },
        )
        summary = f"Unsuspended {target.username}"
        return OperationResult(ok=True, summary=summary, user_facing=summary)

    # ---- /guestpass ----

    async def guestpass(
        self,
        target: TargetUser,
        duration: timedelta,
        *,
        reason: str = "",
        actor: str = "",
    ) -> OperationResult:
        uid = str(target.discord_id)
        if await self.repo.is_blocklisted(uid):
            return OperationResult(
                ok=False,
                summary="user is blocklisted",
                user_facing="User is blocklisted; run /unblock first.",
            )
        user = await self.repo.get_user(uid)
        user_status = str((user or {}).get("status") or "")
        if user_status in ("kicked", "guestpass_expired"):
            return OperationResult(
                ok=False,
                summary="User must be re-invited first",
                user_facing=(
                    f"{target.username} was kicked or their guest pass expired; "
                    "re-invite them first."
                ),
            )
        try:
            jf_id = await self._resolve_jellyfin_id(user, target)
        except ApiError as exc:
            return OperationResult(
                ok=False,
                summary="Could not resolve Jellyfin account",
                user_facing=f"Could not query Jellyfin: {exc}",
            )
        if jf_id is None and user is not None and user.get("status") == "mapped":
            return OperationResult(
                ok=False,
                summary="No Jellyfin account",
                user_facing="No Jellyfin account found for this user; re-invite them first.",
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
                )
            except DmFailed:
                raise
            except ApiError as exc:
                log.error("guestpass: invite creation failed for %s: %s", uid, exc)
                await self._notify_admin(f"⚠️ `/guestpass` for <@{uid}> failed at Wizarr: {exc}")
                return OperationResult(
                    ok=False,
                    summary="Guestpass invite failed",
                    user_facing=(
                        "Couldn't create a guest pass invite right now — "
                        "an admin has been notified."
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
            summary = f"Guest pass invite sent to {target.username}"
            user_facing = (
                f"Guest pass invite sent to {target.username}. The "
                f"{format_duration(duration)} guest pass clock starts when the invite "
                "is redeemed."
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
        dm_text = (
            f"Hi {target.display_name or target.username}! Your guest pass gives you "
            f"access until {expires_at}."
        )
        if reason:
            dm_text += f" Reason: {reason}"
        await self._send_dm(uid, dm_text)
        admin_text = (
            f"🎟️ Guest pass for <@{uid}> (`{target.username}`) set until {expires_at} "
            f"({format_duration(duration)}, action: {action})"
        )
        if reason:
            admin_text += f": {reason}"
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
        summary = f"Guest pass granted to {target.username} until {expires_at}"
        return OperationResult(ok=True, summary=summary, user_facing=summary)

    # ---- /unblock ----

    async def unblock(self, target: TargetUser, *, actor: str = "") -> OperationResult:
        uid = str(target.discord_id)
        removed = await self.repo.remove_blocklist(uid)
        if not removed:
            return OperationResult(
                ok=True,
                summary="Not blocklisted",
                user_facing="User was not blocklisted.",
            )
        await self.webhooks.emit(
            "user.unblocked",
            {"discord": self._discord_data(target), "reason": "", "by": actor},
        )
        await self._notify_admin(f"🔓 Unblocked <@{uid}> (`{target.username}`) by {actor}")
        return OperationResult(
            ok=True,
            summary=f"Unblocked {target.username}",
            user_facing=f"Unblocked {target.username} (media accounts are not restored).",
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
                    f"⚠️ Could not check Jellyfin access state for <@{uid}>: {exc}"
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
                await self._notify_admin(f"⚠️ Could not update Jellyfin access for <@{uid}>: {exc}")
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
            if user is not None and user.get("status") != "kicked":
                await self._send_dm(uid, "Your media server access has been restored.")
            await self._notify_admin(f"▶️ Suspension ended for <@{uid}>")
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
            jf_id = gp.get("jellyfin_user_id") or (user or {}).get("jellyfin_user_id")
            jf_id_str = str(jf_id) if jf_id is not None else None
            discord = _discord_from_row(uid, user)
            if action == "disable":
                await self.reconcile_access(uid)
                dm_text = "Your guest pass has expired. Your media server access has been disabled."
                notice = f"⌛ Guest pass expired for <@{uid}> (access disabled)"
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
                dm_text = (
                    "Your guest pass has expired and your media server account has been removed."
                )
                notice = f"⌛ Guest pass expired for <@{uid}> (accounts deleted)"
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
