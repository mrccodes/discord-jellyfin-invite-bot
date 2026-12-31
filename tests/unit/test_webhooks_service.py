from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest

from usherr.clients.webhooks import DeliveryResponse, HookSpec
from usherr.models import GateBlocked, RelayContent
from usherr.services.webhooks import BACKOFF_SECONDS, WebhookService
from usherr.state import Repository


def _hook(**overrides: Any) -> HookSpec:
    values: dict[str, Any] = {
        "name": "hook",
        "url": "https://hooks.test/hook",
        "events": frozenset({"onboarding.requested"}),
        "retries": 0,
    }
    values.update(overrides)
    return HookSpec(**values)


def _ok(text: str = "{}", status: int = 200) -> DeliveryResponse:
    return DeliveryResponse(ok=True, status=status, text=text, error=None)


def _fail(status: int = 500, error: str = "HTTP 500: boom") -> DeliveryResponse:
    return DeliveryResponse(ok=False, status=status, text="", error=error)


class ScriptedClient:
    """Fake delivery client returning scripted responses and recording calls."""

    def __init__(
        self,
        responses: list[Any] | None = None,
        callback: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict[str, Any]] = []
        self.callback = callback

    async def send(
        self,
        hook: HookSpec,
        body: str,
        *,
        event_id: str,
        delivery_id: str,
        attempt: int,
        event_type: str = "",
    ) -> DeliveryResponse:
        call = {
            "hook": hook,
            "body": body,
            "event_id": event_id,
            "delivery_id": delivery_id,
            "attempt": attempt,
            "event_type": event_type,
        }
        self.calls.append(call)
        if self.callback is not None:
            await self.callback(call)
        if not self.responses:
            return _ok()
        response = self.responses.pop(0)
        if callable(response):
            response = response(call)
        if isinstance(response, Exception):
            raise response
        return response


async def _outbox_rows(repo: Repository) -> list[dict[str, Any]]:
    async with repo.transaction() as conn:
        cursor = await conn.execute("SELECT * FROM webhook_outbox ORDER BY id")
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def _outbox_row_for(repo: Repository, hook_name: str) -> dict[str, Any]:
    rows = [row for row in await _outbox_rows(repo) if row["hook_name"] == hook_name]
    assert len(rows) == 1
    return rows[0]


async def _event_count(repo: Repository) -> int:
    async with repo.transaction() as conn:
        cursor = await conn.execute("SELECT COUNT(*) FROM events")
        row = await cursor.fetchone()
    assert row is not None
    return int(row[0])


def _service(repo, hooks, client, notifier, clock) -> WebhookService:
    return WebhookService(repo, hooks, client, notifier, clock)


async def test_is_enabled_and_matching_hooks_preserves_order(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        hooks = [
            _hook(name="a", events=frozenset({"user.mapped"})),
            _hook(name="b", events=frozenset({"*"})),
            _hook(name="c", events=frozenset({"onboarding.requested"})),
            _hook(name="d", events=frozenset({"user.mapped", "user.suspended"})),
        ]
        service = _service(repo, hooks, ScriptedClient(), None, None)  # type: ignore[arg-type]
        assert service.is_enabled() is True
        assert [h.name for h in service.matching_hooks("user.mapped")] == ["a", "b", "d"]
        assert [h.name for h in service.matching_hooks("member.left")] == ["b"]
        empty = _service(repo, [], ScriptedClient(), None, None)  # type: ignore[arg-type]
        assert empty.is_enabled() is False
        assert empty.matching_hooks("user.mapped") == []
    finally:
        await repo.close()


async def test_emit_stores_event_and_enqueues_non_gate_hooks(
    repository, fake_clock, fake_notifier
) -> None:
    hooks = [
        _hook(name="gate", gate=True, retries=2),
        _hook(
            name="onboard-hook",
            retries=2,
            method="POST",
            headers={"X-A": "b"},
            payload={
                "type": "${event.type}",
                "id": "${event.id}",
                "discord": "${data.discord.id}",
            },
        ),
        _hook(name="wild", events=frozenset({"*"}), retries=0),
        _hook(name="other", events=frozenset({"user.mapped"})),
    ]
    client = ScriptedClient()
    service = _service(repository, hooks, client, fake_notifier, fake_clock)
    data = {"discord": {"id": "42", "username": "alice"}, "source": "command"}

    event = await service.emit("onboarding.requested", data)

    assert event.id.startswith("evt_")
    assert event.type == "onboarding.requested"
    assert event.created_at == fake_clock.iso()
    assert event.data == data
    stored = await repository.get_event(event.id)
    assert stored is not None
    assert stored["type"] == "onboarding.requested"
    assert stored["discord_user_id"] == "42"
    assert stored["created_at"] == fake_clock.iso()
    assert json.loads(stored["payload"]) == data

    rows = await _outbox_rows(repository)
    assert [row["hook_name"] for row in rows] == ["onboard-hook", "wild"]
    first, second = rows
    assert first["event_id"] == event.id
    assert first["url"] == "https://hooks.test/hook"
    assert first["method"] == "POST"
    assert json.loads(first["headers"]) == {"X-A": "b"}
    assert json.loads(first["body"]) == {
        "type": "onboarding.requested",
        "id": event.id,
        "discord": "42",
    }
    assert first["attempts"] == 0
    assert first["max_attempts"] == 3
    assert first["next_attempt_at"] == fake_clock.iso()
    assert first["status"] == "pending"
    assert first["last_status"] is None
    assert first["last_error"] is None
    assert first["delivered_at"] is None

    assert second["max_attempts"] == 1
    assert json.loads(second["headers"]) == {}
    assert json.loads(second["body"]) == event.envelope()
    assert client.calls == []


async def test_emit_rolls_back_event_when_enqueue_fails(
    repository, fake_clock, fake_notifier, monkeypatch
) -> None:
    hook = _hook(name="hook", events=frozenset({"user.mapped"}))
    service = _service(repository, [hook], ScriptedClient(), fake_notifier, fake_clock)

    async def boom(*args, **kwargs):
        raise RuntimeError("enqueue failed")

    monkeypatch.setattr(repository, "enqueue_delivery", boom)
    with pytest.raises(RuntimeError, match="enqueue failed"):
        await service.emit("user.mapped", {"discord": {"id": "1"}})
    assert await _event_count(repository) == 0
    assert await _outbox_rows(repository) == []


async def test_emit_with_no_matching_hooks_still_records_event(
    repository, fake_clock, fake_notifier
) -> None:
    service = _service(
        repository,
        [_hook(name="only", events=frozenset({"user.mapped"}))],
        ScriptedClient(),
        fake_notifier,
        fake_clock,
    )
    event = await service.emit("member.left", {"discord": {"id": "1"}})
    assert await repository.get_event(event.id) is not None
    assert await _outbox_rows(repository) == []


async def test_run_gate_non_onboarding_or_no_hooks_does_not_emit(
    repository, fake_clock, fake_notifier
) -> None:
    client = ScriptedClient()
    service = _service(
        repository,
        [_hook(name="gate", gate=True)],
        client,
        fake_notifier,
        fake_clock,
    )
    assert await service.run_gate("user.mapped", {"discord": {"id": "1"}}) == RelayContent()
    assert await _event_count(repository) == 0
    assert await _outbox_rows(repository) == []
    assert client.calls == []

    empty_service = _service(repository, [], client, fake_notifier, fake_clock)
    assert await empty_service.run_gate("onboarding.requested", {}) == RelayContent()
    assert await _event_count(repository) == 0


async def test_run_gate_only_non_gate_hooks_emits_without_sending(
    repository, fake_clock, fake_notifier
) -> None:
    client = ScriptedClient()
    service = _service(
        repository,
        [_hook(name="audit", gate=False, events=frozenset({"onboarding.requested"}))],
        client,
        fake_notifier,
        fake_clock,
    )
    result = await service.run_gate("onboarding.requested", {"discord": {"id": "1"}})
    assert result == RelayContent()
    assert await _event_count(repository) == 1
    rows = await _outbox_rows(repository)
    assert len(rows) == 1
    assert rows[0]["hook_name"] == "audit"
    assert rows[0]["status"] == "pending"
    assert client.calls == []


async def test_run_gate_success_with_relay_and_merges_hooks(
    repository, fake_clock, fake_notifier
) -> None:
    file_a = base64.b64encode(b"AAA").decode("ascii")
    file_b = base64.b64encode(b"BBBB").decode("ascii")
    file_c = base64.b64encode(b"CCCCC").decode("ascii")
    hooks = [
        _hook(
            name="gate-a",
            gate=True,
            retries=0,
            headers={"X-A": "1"},
            secret="sec",
            timeout_seconds=5,
        ),
        _hook(
            name="gate-b",
            gate=True,
            retries=0,
            payload={"type": "${event.type}", "id": "${event.id}"},
        ),
        _hook(name="audit", retries=1, payload=None),
    ]
    client = ScriptedClient(
        [
            _ok(
                json.dumps(
                    {
                        "dm_message": "Hello",
                        "dm_files": [{"filename": "a.conf", "content_base64": file_a}],
                    }
                )
            ),
            _ok(
                json.dumps(
                    {
                        "dm_message": "World",
                        "dm_files": [
                            {"filename": "b.conf", "content_base64": file_b},
                            {"filename": "c.conf", "content_base64": file_c},
                        ],
                    }
                )
            ),
        ]
    )
    service = _service(repository, hooks, client, fake_notifier, fake_clock)
    data = {"discord": {"id": "7"}, "source": "auto"}

    relay = await service.run_gate("onboarding.requested", data)

    assert relay.dm_message == "Hello\n\nWorld"
    assert [(f.filename, f.content) for f in relay.dm_files] == [
        ("a.conf", b"AAA"),
        ("b.conf", b"BBBB"),
        ("c.conf", b"CCCCC"),
    ]
    assert await _event_count(repository) == 1
    event_id = client.calls[0]["event_id"]
    assert client.calls[0]["event_id"] == client.calls[1]["event_id"] == event_id
    assert [call["hook"].name for call in client.calls] == ["gate-a", "gate-b"]
    assert [call["attempt"] for call in client.calls] == [1, 1]
    assert client.calls[0]["delivery_id"] == f"dlv_{event_id}_gate-a"
    assert client.calls[0]["event_type"] == "onboarding.requested"
    assert client.calls[1]["event_type"] == "onboarding.requested"
    assert client.calls[1]["delivery_id"] == f"dlv_{event_id}_gate-b"
    assert json.loads(client.calls[0]["body"]) == {
        "id": event_id,
        "type": "onboarding.requested",
        "created_at": fake_clock.iso(),
        "data": data,
    }
    assert json.loads(client.calls[1]["body"]) == {
        "type": "onboarding.requested",
        "id": event_id,
    }

    rows = {row["hook_name"]: row for row in await _outbox_rows(repository)}
    assert set(rows) == {"audit", "gate-a", "gate-b"}
    assert rows["audit"]["status"] == "pending"
    assert rows["audit"]["attempts"] == 0
    assert rows["audit"]["max_attempts"] == 2
    for gate_name in ("gate-a", "gate-b"):
        row = rows[gate_name]
        assert row["status"] == "delivered"
        assert row["attempts"] == 1
        assert row["max_attempts"] == 1
        assert row["last_status"] == 200
        assert row["last_error"] is None
        assert row["delivered_at"] == fake_clock.iso()
        assert row["next_attempt_at"] is None
        assert row["event_id"] == event_id


async def test_run_gate_merges_files_and_enforces_limit(
    repository, fake_clock, fake_notifier, monkeypatch, caplog
) -> None:
    import usherr.services.webhooks as webhook_service_module

    def relay_with(names: list[str], size: int = 1) -> str:
        encoded = base64.b64encode(b"x" * size).decode("ascii")
        return json.dumps(
            {"dm_files": [{"filename": name, "content_base64": encoded} for name in names]}
        )

    hooks = [
        _hook(name="gate-a", gate=True),
        _hook(name="gate-b", gate=True),
    ]
    client = ScriptedClient(
        [
            _ok(relay_with(["1.conf", "2.conf", "3.conf"])),
            _ok(relay_with(["4.conf", "5.conf", "6.conf"])),
        ]
    )
    service = _service(repository, hooks, client, fake_notifier, fake_clock)
    with caplog.at_level("WARNING", logger="usherr.services.webhooks"):
        relay = await service.run_gate("onboarding.requested", {})
    assert [f.filename for f in relay.dm_files] == [
        "1.conf",
        "2.conf",
        "3.conf",
        "4.conf",
        "5.conf",
    ]
    assert "exceeded max files" in caplog.text

    monkeypatch.setattr(webhook_service_module, "_MAX_RELAY_BYTES", 5)
    client2 = ScriptedClient(
        [
            _ok(relay_with(["a.conf", "b.conf"], size=3)),
        ]
    )
    service2 = _service(
        repository,
        [_hook(name="gate-size", gate=True)],
        client2,
        fake_notifier,
        fake_clock,
    )
    relay2 = await service2.run_gate("onboarding.requested", {})
    assert [f.filename for f in relay2.dm_files] == ["a.conf"]


async def test_run_gate_retry_then_success_records_every_attempt(
    repository, fake_clock, fake_notifier, monkeypatch
) -> None:
    import usherr.services.webhooks as webhook_service_module

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(webhook_service_module.asyncio, "sleep", fake_sleep)
    hook = _hook(name="gate", gate=True, retries=2)
    snapshots: dict[int, dict[str, Any]] = {}

    async def callback(call: dict[str, Any]) -> None:
        if call["attempt"] in (2, 3):
            snapshots[call["attempt"]] = await _outbox_row_for(repository, "gate")
            # Gating rows must never be claimable by the outbox worker.
            assert await repository.claim_due_deliveries(fake_clock.iso()) == []

    client = ScriptedClient(
        [
            _fail(500, "HTTP 500: first"),
            _fail(503, "HTTP 503: second"),
            _ok("{}"),
        ],
        callback=callback,
    )
    service = _service(repository, [hook], client, fake_notifier, fake_clock)

    relay = await service.run_gate("onboarding.requested", {"discord": {"id": "1"}})

    assert relay == RelayContent()
    assert sleeps == [2, 4]
    assert [call["attempt"] for call in client.calls] == [1, 2, 3]
    event_id = client.calls[0]["event_id"]
    assert all(call["delivery_id"] == f"dlv_{event_id}_gate" for call in client.calls)

    assert snapshots[2]["status"] == "gating"
    assert snapshots[2]["attempts"] == 1
    assert snapshots[2]["last_status"] == 500
    assert snapshots[2]["last_error"] == "HTTP 500: first"
    assert snapshots[2]["next_attempt_at"] == (fake_clock.now() + timedelta(seconds=2)).isoformat(
        timespec="seconds"
    )
    assert snapshots[3]["status"] == "gating"
    assert snapshots[3]["attempts"] == 2
    assert snapshots[3]["last_status"] == 503
    assert snapshots[3]["last_error"] == "HTTP 503: second"
    assert snapshots[3]["next_attempt_at"] == (fake_clock.now() + timedelta(seconds=4)).isoformat(
        timespec="seconds"
    )

    row = await _outbox_row_for(repository, "gate")
    assert row["status"] == "delivered"
    assert row["attempts"] == 3
    assert row["last_status"] == 200
    assert row["last_error"] is None
    assert row["delivered_at"] == fake_clock.iso()
    assert row["next_attempt_at"] is None


async def test_run_gate_failure_block_vs_continue(repository, fake_clock, fake_notifier) -> None:
    block_hooks = [
        _hook(
            name="gate",
            gate=True,
            gate_failure="block",
            retries=0,
            payload={"type": "${event.type}"},
        ),
        _hook(name="audit", retries=0),
    ]
    client = ScriptedClient([_fail(502, "HTTP 502: bad")])
    service = _service(repository, block_hooks, client, fake_notifier, fake_clock)
    with pytest.raises(GateBlocked, match="onboarding gate 'gate' failed: HTTP 502: bad"):
        await service.run_gate("onboarding.requested", {"discord": {"id": "1"}})
    assert await _event_count(repository) == 1
    rows = {row["hook_name"]: row for row in await _outbox_rows(repository)}
    assert rows["audit"]["status"] == "pending"
    gate_row = rows["gate"]
    assert gate_row["status"] == "failed"
    assert gate_row["attempts"] == 1
    assert gate_row["last_status"] == 502
    assert gate_row["last_error"] == "HTTP 502: bad"
    assert gate_row["next_attempt_at"] is None
    assert gate_row["delivered_at"] is None
    assert json.loads(gate_row["body"]) == {"type": "onboarding.requested"}
    event_id = client.calls[0]["event_id"]
    assert fake_notifier.admin_messages == [
        f"⚠️ Onboarding gate 'gate' failed (event {event_id}): HTTP 502: bad"
    ]
    assert json.loads(client.calls[0]["body"]) == {"type": "onboarding.requested"}


async def test_run_gate_failure_continue_and_next_gate_runs(
    repository, fake_clock, fake_notifier, caplog
) -> None:
    hooks = [
        _hook(name="gate-continue", gate=True, gate_failure="continue", retries=0),
        _hook(name="gate-ok", gate=True, retries=0),
        _hook(name="audit", retries=0),
    ]
    client = ScriptedClient(
        [
            _fail(500, "HTTP 500: no"),
            _ok(json.dumps({"dm_message": "from two"})),
        ]
    )
    service = _service(repository, hooks, client, fake_notifier, fake_clock)
    with caplog.at_level("WARNING", logger="usherr.services.webhooks"):
        relay = await service.run_gate("onboarding.requested", {"discord": {"id": "1"}})
    assert relay == RelayContent(dm_message="from two")
    rows = {row["hook_name"]: row for row in await _outbox_rows(repository)}
    assert rows["gate-continue"]["status"] == "failed"
    assert rows["gate-continue"]["last_error"] == "HTTP 500: no"
    assert rows["gate-ok"]["status"] == "delivered"
    assert rows["audit"]["status"] == "pending"
    assert "continuing" in caplog.text
    assert fake_notifier.admin_messages == []
    assert [call["hook"].name for call in client.calls] == ["gate-continue", "gate-ok"]


async def test_run_gate_retries_exhausted_blocks_with_attempt_count(
    repository, fake_clock, fake_notifier, monkeypatch
) -> None:
    import usherr.services.webhooks as webhook_service_module

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(webhook_service_module.asyncio, "sleep", fake_sleep)
    hook = _hook(name="gate", gate=True, retries=2, gate_failure="block")
    client = ScriptedClient(
        [
            _fail(500, "HTTP 500: one"),
            _fail(500, "HTTP 500: two"),
            _fail(503, "HTTP 503: three"),
        ]
    )
    service = _service(repository, [hook], client, fake_notifier, fake_clock)
    with pytest.raises(GateBlocked, match="HTTP 503: three"):
        await service.run_gate("onboarding.requested", {})
    assert sleeps == [2, 4]
    assert [call["attempt"] for call in client.calls] == [1, 2, 3]
    row = await _outbox_row_for(repository, "gate")
    assert row["status"] == "failed"
    assert row["attempts"] == 3
    assert row["max_attempts"] == 3
    assert row["last_status"] == 503
    assert row["last_error"] == "HTTP 503: three"
    assert row["delivered_at"] is None
    assert len(fake_notifier.admin_messages) == 1
    assert "Onboarding gate 'gate' failed" in fake_notifier.admin_messages[0]
    assert "HTTP 503: three" in fake_notifier.admin_messages[0]


async def test_run_gate_respects_total_budget(
    repository, fake_clock, fake_notifier, monkeypatch
) -> None:
    import usherr.services.webhooks as webhook_service_module

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(webhook_service_module.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(webhook_service_module, "_GATE_BUDGET_SECONDS", 0)
    hook = _hook(name="gate", gate=True, retries=5, gate_failure="block")
    client = ScriptedClient([_fail(500, "HTTP 500: fast")])
    service = _service(repository, [hook], client, fake_notifier, fake_clock)
    with pytest.raises(GateBlocked):
        await service.run_gate("onboarding.requested", {})
    assert sleeps == []
    assert len(client.calls) == 1
    row = await _outbox_row_for(repository, "gate")
    assert row["status"] == "failed"
    assert row["attempts"] == 1


async def test_recover_interrupted_gates_and_delivering_rows(
    repository, fake_clock, fake_notifier
) -> None:
    gate_id = await repository.enqueue_delivery(
        event_id="evt_gate",
        hook_name="gate",
        url="https://hooks.test/gate",
        method="POST",
        headers_json={},
        body="{}",
        max_attempts=2,
        next_attempt_at=fake_clock.iso(),
        status="gating",
    )
    delivery_id = await repository.enqueue_delivery(
        event_id="evt_delivery",
        hook_name="audit",
        url="https://hooks.test/audit",
        method="POST",
        headers_json={},
        body="{}",
        max_attempts=2,
        next_attempt_at=fake_clock.iso(),
    )
    claimed = await repository.claim_due_deliveries(fake_clock.iso())
    assert [row["id"] for row in claimed] == [delivery_id]

    hook = _hook(name="audit", events=frozenset({"user.mapped"}))
    service = _service(repository, [hook], ScriptedClient(), fake_notifier, fake_clock)
    recovered = await service.recover_interrupted_gates()
    assert recovered == 1
    assert len(fake_notifier.admin_messages) == 1
    notice = fake_notifier.admin_messages[0]
    assert "gate" in notice
    assert "evt_gate" in notice
    assert "interrupted by a restart" in notice

    rows = {row["id"]: row for row in await _outbox_rows(repository)}
    assert rows[gate_id]["status"] == "failed"
    assert rows[gate_id]["last_error"] == "gate interrupted by restart"
    assert rows[gate_id]["next_attempt_at"] is None
    assert rows[delivery_id]["status"] == "pending"
    # Idempotent: a second startup recovery changes and notifies nothing.
    assert await service.recover_interrupted_gates() == 0
    assert len(fake_notifier.admin_messages) == 1
    re_claimed = await repository.claim_due_deliveries(fake_clock.iso())
    assert [row["id"] for row in re_claimed] == [delivery_id]


async def test_drain_outbox_concurrent_calls_do_not_duplicate_deliveries(
    repository, fake_clock, fake_notifier
) -> None:
    hook = _hook(name="audit", events=frozenset({"user.mapped"}), retries=0)

    async def slow_callback(call: dict[str, Any]) -> None:
        await asyncio.sleep(0.01)

    client = ScriptedClient(callback=slow_callback)
    service = _service(repository, [hook], client, fake_notifier, fake_clock)
    await service.emit("user.mapped", {"discord": {"id": "1"}})

    first, second = await asyncio.gather(service.drain_outbox(), service.drain_outbox())
    assert sorted([first, second]) == [0, 1]
    assert len(client.calls) == 1
    row = await _outbox_row_for(repository, "audit")
    assert row["status"] == "delivered"
    assert row["attempts"] == 1


async def test_drain_outbox_success_reconstructs_hook(
    repository, fake_clock, fake_notifier
) -> None:
    hook = _hook(
        name="audit",
        events=frozenset({"user.mapped"}),
        retries=1,
        method="PATCH",
        headers={"Authorization": "Bearer x"},
        secret="sec",
        timeout_seconds=12,
    )
    client = ScriptedClient([_ok("{}", status=201)])
    service = _service(repository, [hook], client, fake_notifier, fake_clock)
    event = await service.emit("user.mapped", {"discord": {"id": "1"}})

    processed = await service.drain_outbox()

    assert processed == 1
    assert len(client.calls) == 1
    call = client.calls[0]
    sent_hook = call["hook"]
    assert sent_hook.name == "audit"
    assert sent_hook.url == hook.url
    assert sent_hook.method == "PATCH"
    assert sent_hook.headers == {"Authorization": "Bearer x"}
    assert sent_hook.secret == "sec"
    assert sent_hook.timeout_seconds == 12
    assert sent_hook.events == frozenset()
    assert call["body"] == json.dumps(event.envelope())
    assert call["event_id"] == event.id
    assert call["delivery_id"] == f"dlv_{event.id}_audit"
    assert call["attempt"] == 1
    assert call["event_type"] == "user.mapped"

    row = await _outbox_row_for(repository, "audit")
    assert row["status"] == "delivered"
    assert row["attempts"] == 1
    assert row["last_status"] == 201
    assert row["last_error"] is None
    assert row["delivered_at"] == fake_clock.iso()
    assert row["next_attempt_at"] is None
    assert await service.drain_outbox() == 0


async def test_drain_outbox_backoff_and_final_failure_admin_notice(
    repository, fake_clock, fake_notifier
) -> None:
    hook = _hook(
        name="audit",
        events=frozenset({"user.mapped"}),
        retries=5,
    )
    responses = [_fail(500, "HTTP 500: attempt") for _ in range(5)]
    responses.append(_fail(500, "HTTP 500: final boom"))
    client = ScriptedClient(responses)
    service = _service(repository, [hook], client, fake_notifier, fake_clock)
    event = await service.emit("user.mapped", {"discord": {"id": "1"}})

    for attempt in range(1, 6):
        assert await service.drain_outbox() == 1
        row = await _outbox_row_for(repository, "audit")
        delay = BACKOFF_SECONDS[attempt - 1]
        assert row["status"] == "pending"
        assert row["attempts"] == attempt
        assert row["last_status"] == 500
        assert row["last_error"] == "HTTP 500: attempt"
        assert row["next_attempt_at"] == (fake_clock.now() + timedelta(seconds=delay)).isoformat(
            timespec="seconds"
        )
        assert row["delivered_at"] is None
        fake_clock.advance(seconds=delay - 1)
        assert await service.drain_outbox() == 0
        fake_clock.advance(seconds=1)

    assert await service.drain_outbox() == 1
    row = await _outbox_row_for(repository, "audit")
    assert row["status"] == "failed"
    assert row["attempts"] == 6
    assert row["max_attempts"] == 6
    assert row["last_status"] == 500
    assert row["last_error"] == "HTTP 500: final boom"
    assert row["next_attempt_at"] is None
    assert row["delivered_at"] is None
    assert fake_notifier.admin_messages == [
        f"⚠️ Webhook 'audit' failed permanently after 6 attempts "
        f"(event {event.id}): HTTP 500: final boom"
    ]
    assert [call["attempt"] for call in client.calls] == [1, 2, 3, 4, 5, 6]
    assert all(call["delivery_id"] == f"dlv_{event.id}_audit" for call in client.calls)
    assert await service.drain_outbox() == 0


async def test_drain_outbox_single_attempt_failure_notifies_admin(
    repository, fake_clock, fake_notifier
) -> None:
    hook = _hook(name="audit", events=frozenset({"user.mapped"}), retries=0)
    client = ScriptedClient([_fail(404, "HTTP 404: gone")])
    service = _service(repository, [hook], client, fake_notifier, fake_clock)
    event = await service.emit("user.mapped", {"discord": {"id": "1"}})
    assert await service.drain_outbox() == 1
    row = await _outbox_row_for(repository, "audit")
    assert row["status"] == "failed"
    assert row["attempts"] == 1
    assert fake_notifier.admin_messages == [
        f"⚠️ Webhook 'audit' failed permanently after 1 attempts (event {event.id}): HTTP 404: gone"
    ]


async def test_drain_outbox_missing_hook_marks_failed(
    repository, fake_clock, fake_notifier
) -> None:
    hook = _hook(name="gone", events=frozenset({"user.mapped"}), retries=2)
    client = ScriptedClient()
    emit_service = _service(repository, [hook], client, fake_notifier, fake_clock)
    await emit_service.emit("user.mapped", {"discord": {"id": "1"}})

    service = _service(repository, [], client, fake_notifier, fake_clock)
    assert await service.drain_outbox() == 1
    row = await _outbox_row_for(repository, "gone")
    assert row["status"] == "failed"
    assert row["attempts"] == 0
    assert row["last_status"] is None
    assert row["last_error"] == "unknown webhook hook: gone"
    assert row["next_attempt_at"] is None
    assert row["delivered_at"] is None
    assert client.calls == []
    assert fake_notifier.admin_messages == []


async def test_drain_outbox_exception_isolated_between_rows(
    repository, fake_clock, fake_notifier, caplog
) -> None:
    hooks = [
        _hook(name="a", events=frozenset({"user.mapped"}), retries=0),
        _hook(name="b", events=frozenset({"user.mapped"}), retries=0),
    ]
    client = ScriptedClient([RuntimeError("boom"), _ok("{}")])
    service = _service(repository, hooks, client, fake_notifier, fake_clock)
    await service.emit("user.mapped", {"discord": {"id": "1"}})

    with caplog.at_level("ERROR", logger="usherr.services.webhooks"):
        assert await service.drain_outbox() == 2

    rows = {row["hook_name"]: row for row in await _outbox_rows(repository)}
    assert rows["a"]["status"] == "failed"
    assert rows["a"]["last_error"] == "RuntimeError: boom"
    assert rows["a"]["attempts"] == 0
    assert rows["b"]["status"] == "delivered"
    assert rows["b"]["attempts"] == 1
    assert rows["b"]["last_status"] == 200
    assert "webhook outbox delivery failed" in caplog.text


async def test_drain_outbox_limit(repository, fake_clock, fake_notifier) -> None:
    hook = _hook(name="wild", events=frozenset({"*"}), retries=0)
    client = ScriptedClient()
    service = _service(repository, [hook], client, fake_notifier, fake_clock)
    for event_type in ("user.mapped", "user.suspended", "user.unblocked"):
        await service.emit(event_type, {"discord": {"id": "1"}})

    assert await service.drain_outbox(limit=2) == 2
    pending = await repository.list_pending_deliveries()
    assert len(pending) == 1
    assert await service.drain_outbox(limit=2) == 1
    assert await repository.list_pending_deliveries() == []
    assert len(client.calls) == 3


async def test_drain_outbox_resumes_after_restart(settings, fake_clock, fake_notifier) -> None:
    hook = _hook(name="audit", events=frozenset({"user.mapped"}), retries=1)
    repo1 = Repository(settings.state_path)
    await repo1.initialize()
    client1 = ScriptedClient([_fail(500, "HTTP 500: transient")])
    service1 = _service(repo1, [hook], client1, fake_notifier, fake_clock)
    event = await service1.emit("user.mapped", {"discord": {"id": "1"}})
    assert await service1.drain_outbox() == 1
    pending = await repo1.list_pending_deliveries()
    assert len(pending) == 1
    assert pending[0]["attempts"] == 1
    assert pending[0]["status"] == "pending"
    await repo1.close()

    repo2 = Repository(settings.state_path)
    await repo2.initialize()
    try:
        fake_clock.advance(seconds=15)
        client2 = ScriptedClient([_ok("{}")])
        service2 = _service(repo2, [hook], client2, fake_notifier, fake_clock)
        assert await service2.drain_outbox() == 1
        row = await _outbox_row_for(repo2, "audit")
        assert row["status"] == "delivered"
        assert row["attempts"] == 2
        assert row["last_status"] == 200
        assert row["delivered_at"] == fake_clock.iso()
        assert row["event_id"] == event.id
        assert client2.calls[0]["attempt"] == 2
        assert client2.calls[0]["delivery_id"] == f"dlv_{event.id}_audit"
    finally:
        await repo2.close()
