"""Plain domain models shared by services, cogs and clients.

These types deliberately avoid Discord UI types so business logic can be tested
without a gateway connection.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .i18n import translate


@dataclass(frozen=True)
class TargetUser:
    """A Discord user translated into a plain value object."""

    discord_id: str
    username: str
    display_name: str
    roles: tuple[int, ...] = ()
    in_guild: bool = True
    is_bot: bool = False


@dataclass(frozen=True)
class StepResult:
    """Outcome of a single step in a multi-step operation."""

    name: str
    ok: bool
    detail: str = ""
    skipped: bool = False


@dataclass(frozen=True)
class OperationResult:
    """Structured result for admin commands with per-step reporting."""

    ok: bool
    summary: str
    steps: tuple[StepResult, ...] = ()
    user_facing: str = ""

    @property
    def failed_steps(self) -> tuple[StepResult, ...]:
        return tuple(step for step in self.steps if not step.ok and not step.skipped)

    def format_report(self, locale: str | None = None) -> str:
        lines: list[str] = []
        if self.summary:
            lines.append(self.summary)
        for step in self.steps:
            if step.skipped:
                status = translate("bot.report.status.skipped", locale=locale)
            elif step.ok:
                status = translate("bot.report.status.ok", locale=locale)
            else:
                status = translate("bot.report.status.failed", locale=locale)
            if step.detail:
                lines.append(
                    translate(
                        "bot.report.step_detail",
                        locale=locale,
                        name=step.name,
                        status=status,
                        detail=step.detail,
                    )
                )
            else:
                lines.append(
                    translate(
                        "bot.report.step",
                        locale=locale,
                        name=step.name,
                        status=status,
                    )
                )
        return "\n".join(lines)


@dataclass(frozen=True)
class RelayFile:
    """A file attached to a webhook relay DM."""

    filename: str
    content: bytes


@dataclass(frozen=True)
class RelayContent:
    """DM content relayed from a gate webhook response."""

    dm_message: str = ""
    dm_files: tuple[RelayFile, ...] = ()


@dataclass(frozen=True)
class Event:
    """Audit/webhook event envelope."""

    id: str
    type: str
    created_at: str
    data: dict[str, Any] = field(default_factory=dict)

    def envelope(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "created_at": self.created_at,
            "data": self.data,
        }


class DmFailed(RuntimeError):
    """The user could not be DM'd (DMs closed / blocked)."""


class GateBlocked(RuntimeError):
    """An onboarding gate webhook failed closed and blocked onboarding."""


class DurationError(ValueError):
    """A human duration string could not be parsed or was out of range."""


class NotFoundError(RuntimeError):
    """A requested domain record was not found."""
