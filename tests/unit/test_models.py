from __future__ import annotations

import pytest

from tests.unit.test_onboarding import SYNTH_A, install_synthetic_locale
from usherr.models import (
    DmFailed,
    DurationError,
    Event,
    GateBlocked,
    NotFoundError,
    OperationResult,
    RelayContent,
    RelayFile,
    StepResult,
    TargetUser,
)


def test_target_user_defaults() -> None:
    user = TargetUser(discord_id="1", username="alice", display_name="Alice")
    assert user.roles == ()
    assert user.in_guild is True
    assert user.is_bot is False


def test_operation_result_report_and_failed_steps() -> None:
    steps = (
        StepResult("blocklist", True),
        StepResult("jellyfin", False, "timeout"),
        StepResult("seerr", True, "already gone", skipped=True),
        StepResult("discord", False),
    )
    result = OperationResult(
        ok=False,
        summary="Kick Alice",
        steps=steps,
        user_facing="Done with issues.",
    )
    assert result.failed_steps == (steps[1], steps[3])
    report = result.format_report()
    assert report.splitlines() == [
        "Kick Alice",
        "- blocklist: ok",
        "- jellyfin: failed (timeout)",
        "- seerr: skipped (already gone)",
        "- discord: failed",
    ]


def test_operation_result_empty_summary() -> None:
    result = OperationResult(ok=True, summary="")
    assert result.format_report() == ""
    assert result.failed_steps == ()


def test_operation_result_report_localized(monkeypatch) -> None:
    install_synthetic_locale(
        monkeypatch,
        SYNTH_A,
        {
            "bot": {
                "report": {
                    "status": {"failed": "S-FAIL", "ok": "S-OK", "skipped": "S-SKIP"},
                    "step": "S-STEP {{name}}={{status}}",
                    "step_detail": "S-DETAIL {{name}}={{status}}/{{detail}}",
                }
            }
        },
    )
    result = OperationResult(
        ok=False,
        summary="Summary",
        steps=(
            StepResult("blocklist", True),
            StepResult("jellyfin", False, "timeout"),
            StepResult("seerr", True, "already gone", skipped=True),
        ),
    )
    report = result.format_report(locale=SYNTH_A)
    assert report.splitlines() == [
        "Summary",
        "S-STEP blocklist=S-OK",
        "S-DETAIL jellyfin=S-FAIL/timeout",
        "S-DETAIL seerr=S-SKIP/already gone",
    ]
    # Unsupported locale falls back to the English catalog.
    assert result.format_report(locale="fr-FR").splitlines() == [
        "Summary",
        "- blocklist: ok",
        "- jellyfin: failed (timeout)",
        "- seerr: skipped (already gone)",
    ]


def test_relay_models() -> None:
    file = RelayFile(filename="usherr.conf", content=b"abc")
    content = RelayContent(dm_message="hi", dm_files=(file,))
    assert content.dm_files[0].content == b"abc"
    assert RelayContent().dm_message == ""


def test_event_envelope() -> None:
    event = Event(
        id="evt_123",
        type="user.mapped",
        created_at="2026-01-01T00:00:00+00:00",
        data={"discord": {"id": "1"}},
    )
    assert event.envelope() == {
        "id": "evt_123",
        "type": "user.mapped",
        "created_at": "2026-01-01T00:00:00+00:00",
        "data": {"discord": {"id": "1"}},
    }


def test_exceptions_are_typed() -> None:
    assert issubclass(DmFailed, RuntimeError)
    assert issubclass(GateBlocked, RuntimeError)
    assert issubclass(NotFoundError, RuntimeError)
    assert issubclass(DurationError, ValueError)
    with pytest.raises(RuntimeError):
        raise GateBlocked("blocked")
