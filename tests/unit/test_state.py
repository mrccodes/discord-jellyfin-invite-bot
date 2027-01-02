from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import aiosqlite
import pytest

from usherr.models import Event
from usherr.state import MIGRATIONS, Repository


async def _table_names(repo: Repository) -> set[str]:
    async with repo.transaction() as conn:
        cursor = await conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        rows = await cursor.fetchall()
    return {row[0] for row in rows}


async def test_initialize_creates_schema_and_is_idempotent(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    await repo.initialize()
    try:
        tables = await _table_names(repo)
        assert {
            "schema_version",
            "users",
            "invitations",
            "suspensions",
            "guestpasses",
            "blocklist",
            "events",
            "webhook_outbox",
        } <= tables
        async with repo.transaction() as conn:
            cursor = await conn.execute("SELECT version FROM schema_version")
            versions = [int(row[0]) for row in await cursor.fetchall()]
            cursor = await conn.execute("PRAGMA journal_mode")
            journal = await cursor.fetchone()
            cursor = await conn.execute("PRAGMA busy_timeout")
            timeout = await cursor.fetchone()
        assert versions == [version for version, _ in MIGRATIONS]
        assert str(journal[0]).lower() == "wal"
        assert int(timeout[0]) == 5000
    finally:
        await repo.close()


async def test_methods_require_initialization(tmp_path: Path) -> None:
    repo = Repository(tmp_path / "usherr.db")
    with pytest.raises(RuntimeError, match="not initialized"):
        await repo.get_user("1")
    await repo.close()  # closing before initialize is a no-op


async def test_transaction_rollback_and_nested_transactions(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        with pytest.raises(RuntimeError, match="boom"):
            async with repo.transaction():
                await repo.upsert_user(discord_user_id="1", status="pending")
                raise RuntimeError("boom")
        assert await repo.get_user("1") is None

        with pytest.raises(RuntimeError, match="boom"):
            async with repo.transaction():
                await repo.upsert_user(discord_user_id="2", status="pending")
                async with repo.transaction():
                    await repo.upsert_user(discord_user_id="3", status="pending")
                raise RuntimeError("boom")
        assert await repo.list_users() == []
    finally:
        await repo.close()


async def test_users_crud(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        user = await repo.upsert_user(
            discord_user_id=123,
            discord_username="alice",
            discord_display_name="Alice",
            status="pending",
            source="command",
            channel_hidden=None,
            admin_notified=False,
        )
        assert user["discord_user_id"] == "123"
        assert user["discord_username"] == "alice"
        assert user["error_count"] == 0
        assert user["admin_notified"] == 0
        assert user["channel_hidden"] is None
        assert user["status"] == "pending"
        assert user["created_at"]

        updated = await repo.upsert_user(
            discord_user_id="123",
            status="mapped",
            jellyfin_user_id=99,
            seerr_user_id=77,
            admin_notified=True,
            channel_hidden=True,
            error_count=2,
        )
        assert updated["status"] == "mapped"
        assert updated["discord_username"] == "alice"
        assert updated["jellyfin_user_id"] == "99"
        assert updated["seerr_user_id"] == "77"
        assert updated["admin_notified"] == 1
        assert updated["channel_hidden"] == 1
        assert updated["error_count"] == 2
        assert updated["created_at"] == user["created_at"]

        updated_false = await repo.upsert_user(discord_user_id="123", channel_hidden=False)
        assert updated_false["channel_hidden"] == 0
        assert updated_false["status"] == "mapped"

        await repo.upsert_user(discord_user_id="456", status="used")
        await repo.upsert_user(discord_user_id="789", status="mapped")

        fetched = await repo.get_user("123")
        assert fetched is not None
        assert fetched["discord_username"] == "alice"
        assert await repo.get_user("missing") is None

        all_users = await repo.list_users()
        assert {u["discord_user_id"] for u in all_users} == {"123", "456", "789"}
        mapped = await repo.list_users(["mapped"])
        assert {u["discord_user_id"] for u in mapped} == {"123", "789"}
        assert await repo.list_users([]) == []

        with pytest.raises(ValueError, match="discord_user_id is required"):
            await repo.upsert_user()
        with pytest.raises(ValueError, match="unknown user fields"):
            await repo.upsert_user(discord_user_id="1", bogus=1)
    finally:
        await repo.close()


async def test_invitations_crud_and_single_pending_invariant(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        first = await repo.create_invitation(
            discord_user_id="1",
            wizarr_invite_id=100,
            invite_code="abc",
            invite_url="https://join.test/j/abc",
            source="command",
        )
        assert first["id"] == 1
        assert first["status"] == "pending"
        assert first["wizarr_invite_id"] == "100"
        assert first["is_guestpass"] == 0

        second = await repo.create_invitation(
            discord_user_id="1",
            wizarr_invite_id=101,
            invite_code="def",
            source="admin",
            expires_at="2026-02-01T00:00:00+00:00",
            is_guestpass=True,
        )
        assert second["id"] == 2
        assert second["is_guestpass"] == 1
        pending = await repo.list_invitations(["pending"])
        assert [row["id"] for row in pending] == [2]
        old = await repo.find_invitation_by_wizarr_id(100)
        assert old is not None and old["status"] == "deleted"
        assert await repo.find_invitation_by_wizarr_id("101") == second

        await repo.update_invitation(
            "1", status="used", used_by="alice", used_at="2026-01-02T00:00:00+00:00"
        )
        current = await repo.get_invitation("1")
        assert current is not None
        assert current["id"] == 2
        assert current["status"] == "used"
        assert current["used_by"] == "alice"

        third = await repo.create_invitation(
            discord_user_id="1", status="used", wizarr_invite_id=102
        )
        assert third["id"] == 3
        assert await repo.find_invitation_by_wizarr_id("missing") is None
        assert [r["id"] for r in await repo.list_invitations()] == [1, 2, 3]
        assert [r["id"] for r in await repo.list_invitations(["used"])] == [2, 3]
        assert await repo.list_invitations([]) == []

        await repo.update_invitation("1", status="pending")
        current = await repo.get_invitation("1")
        assert current is not None and current["id"] == 3
        pending = await repo.list_invitations(["pending"])
        assert [row["id"] for row in pending] == [3]

        await repo.update_invitation("missing-user", status="used")
        await repo.update_invitation("1")  # no-op with no fields

        with pytest.raises(ValueError, match="discord_user_id is required"):
            await repo.create_invitation(status="pending")
        with pytest.raises(ValueError, match="unknown invitation fields"):
            await repo.create_invitation(discord_user_id="1", nope=1)
        with pytest.raises(ValueError, match="unknown invitation fields"):
            await repo.update_invitation("1", nope=1)
    finally:
        await repo.close()


async def test_invitation_unique_pending_index(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        await repo.create_invitation(discord_user_id="1", status="pending")
        async with repo.transaction() as conn:
            with pytest.raises(sqlite3.IntegrityError):
                await conn.execute(
                    "INSERT INTO invitations (discord_user_id, status, created_at) "
                    "VALUES ('1', 'pending', '2026-01-01T00:00:00+00:00')"
                )
    finally:
        await repo.close()


async def test_invitation_targeted_updates_by_id(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        first = await repo.create_invitation(
            discord_user_id="1", wizarr_invite_id=100, status="pending"
        )
        second = await repo.create_invitation(
            discord_user_id="1", wizarr_invite_id=200, status="pending"
        )
        assert (await repo.get_invitation_by_id(first["id"]))["status"] == "deleted"
        assert (await repo.get_invitation_by_id(second["id"]))["status"] == "pending"
        assert await repo.get_invitation_by_id(99999) is None

        await repo.update_invitation_by_id(
            first["id"], status="used", used_by="alice", wizarr_invite_id=999
        )
        first_row = await repo.get_invitation_by_id(first["id"])
        assert first_row is not None
        assert first_row["status"] == "used"
        assert first_row["used_by"] == "alice"
        assert first_row["wizarr_invite_id"] == "999"
        # Updating the older row by id must not touch the replacement row.
        second_row = await repo.get_invitation_by_id(second["id"])
        assert second_row is not None
        assert second_row["status"] == "pending"
        found = await repo.find_invitation_by_wizarr_id("999")
        assert found is not None and found["id"] == first["id"]

        # Setting an older row to pending supersedes the other pending row.
        await repo.update_invitation_by_id(first["id"], status="pending")
        assert (await repo.get_invitation_by_id(second["id"]))["status"] == "deleted"
        pending = await repo.list_invitations(["pending"])
        assert [row["id"] for row in pending] == [first["id"]]

        await repo.update_invitation_by_id(99999, status="used")
        await repo.update_invitation_by_id(first["id"])
        with pytest.raises(ValueError, match="unknown invitation fields"):
            await repo.update_invitation_by_id(first["id"], bogus=1)
    finally:
        await repo.close()


async def test_suspensions_crud_and_invariant(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        assert await repo.get_active_suspension("1") is None
        created = await repo.upsert_active_suspension(
            discord_user_id=1,
            jellyfin_user_id=42,
            starts_at="2026-01-01T00:00:00+00:00",
            ends_at="2026-01-02T00:00:00+00:00",
            reason="rule break",
            created_by="admin",
            original_disabled=False,
        )
        assert created["id"] == 1
        assert created["status"] == "active"
        assert created["jellyfin_user_id"] == "42"
        assert created["original_disabled"] == 0

        updated = await repo.upsert_active_suspension(
            discord_user_id="1", ends_at="2026-01-03T00:00:00+00:00"
        )
        assert updated["id"] == 1
        assert updated["ends_at"] == "2026-01-03T00:00:00+00:00"
        assert updated["reason"] == "rule break"
        active = await repo.list_active_suspensions()
        assert len(active) == 1
        assert active[0]["id"] == 1

        await repo.upsert_active_suspension(
            discord_user_id="2", ends_at="2026-01-05T00:00:00+00:00"
        )
        assert len(await repo.list_active_suspensions()) == 2
        assert await repo.get_active_suspension("1") is not None

        await repo.end_suspension(1, status="ended", ended_at="2026-01-02T00:00:00+00:00")
        assert await repo.get_active_suspension("1") is None
        assert [row["id"] for row in await repo.list_active_suspensions()] == [2]
        created_again = await repo.upsert_active_suspension(
            discord_user_id="1",
            ends_at="2026-02-01T00:00:00+00:00",
            original_disabled=True,
        )
        assert created_again["id"] == 3
        assert created_again["original_disabled"] == 1
        await repo.end_suspension(3, status="cancelled", ended_at="2026-01-02T00:00:00+00:00")

        with pytest.raises(ValueError, match="ends_at is required"):
            await repo.upsert_active_suspension(discord_user_id="9")
        with pytest.raises(ValueError, match="discord_user_id is required"):
            await repo.upsert_active_suspension(ends_at="2026-01-01T00:00:00+00:00")
        with pytest.raises(ValueError, match="status='active'"):
            await repo.upsert_active_suspension(
                discord_user_id="9", ends_at="2026-01-01T00:00:00+00:00", status="ended"
            )
        with pytest.raises(ValueError, match="unknown suspension fields"):
            await repo.upsert_active_suspension(
                discord_user_id="9", ends_at="2026-01-01T00:00:00+00:00", nope=1
            )
        with pytest.raises(ValueError, match="status must be"):
            await repo.end_suspension(2, status="active", ended_at="2026-01-01T00:00:00+00:00")
    finally:
        await repo.close()


async def test_guestpasses_crud_and_invariants(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        assert await repo.get_active_guestpass("1") is None
        pending = await repo.upsert_active_guestpass(
            discord_user_id="1",
            duration_seconds=3600,
            created_by="admin",
            status="pending_redemption",
        )
        assert pending["status"] == "pending_redemption"
        assert pending["expires_at"] is None
        assert pending["action"] == "disable"
        assert pending["ended_at"] is None

        activated = await repo.upsert_active_guestpass(
            discord_user_id="1",
            status="active",
            expires_at="2026-01-01T13:00:00+00:00",
            jellyfin_user_id=55,
            action="delete",
        )
        assert activated["id"] == pending["id"]
        assert activated["status"] == "active"
        assert activated["expires_at"] == "2026-01-01T13:00:00+00:00"
        assert activated["jellyfin_user_id"] == "55"
        assert activated["action"] == "delete"
        assert len(await repo.list_active_guestpasses()) == 1

        await repo.upsert_active_guestpass(
            discord_user_id="2", duration_seconds=60, status="active"
        )
        assert len(await repo.list_active_guestpasses()) == 2

        await repo.finish_guestpass(
            activated["id"], status="expired", ended_at="2026-01-01T13:00:00+00:00"
        )
        assert await repo.get_active_guestpass("1") is None
        finished = await repo.list_active_guestpasses()
        assert [row["discord_user_id"] for row in finished] == ["2"]

        await repo.cancel_guestpasses_for_user("2", "2026-01-01T12:00:00+00:00")
        assert await repo.get_active_guestpass("2") is None

        created_after = await repo.upsert_active_guestpass(
            discord_user_id="1", duration_seconds=120, status="pending_redemption"
        )
        assert created_after["id"] != pending["id"]

        with pytest.raises(ValueError, match="discord_user_id is required"):
            await repo.upsert_active_guestpass(duration_seconds=10)
        with pytest.raises(ValueError, match="duration_seconds is required"):
            await repo.upsert_active_guestpass(discord_user_id="3")
        with pytest.raises(ValueError, match="status must be"):
            await repo.upsert_active_guestpass(
                discord_user_id="3", duration_seconds=10, status="expired"
            )
        with pytest.raises(ValueError, match="unknown guestpass fields"):
            await repo.upsert_active_guestpass(discord_user_id="3", duration_seconds=10, nope=1)
        with pytest.raises(ValueError, match="status must be"):
            await repo.finish_guestpass(1, status="active", ended_at="now")
    finally:
        await repo.close()


async def test_guestpass_clears_superseded_duplicates_via_direct_insert(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        # Bypass the unique index only to simulate a legacy/corrupt duplicate row set.
        async with repo.transaction() as conn:
            await conn.execute("DROP INDEX uq_guestpasses_open_user")
            await conn.execute(
                "INSERT INTO guestpasses (discord_user_id, duration_seconds, status, "
                "created_at) VALUES ('1', 60, 'active', '2026-01-01T00:00:00+00:00')"
            )
            await conn.execute(
                "INSERT INTO guestpasses (discord_user_id, duration_seconds, status, "
                "created_at) VALUES ('1', 120, 'pending_redemption', "
                "'2026-01-01T00:01:00+00:00')"
            )
        result = await repo.upsert_active_guestpass(discord_user_id="1", duration_seconds=300)
        assert result["id"] == 2
        async with repo.transaction() as conn:
            cursor = await conn.execute("SELECT id, status FROM guestpasses ORDER BY id")
            rows = await cursor.fetchall()
        assert [(row[0], row[1]) for row in rows] == [(1, "cancelled"), (2, "pending_redemption")]
    finally:
        await repo.close()


async def test_blocklist_crud(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        assert await repo.is_blocklisted("1") is False
        assert await repo.get_blocklist("1") is None
        await repo.add_blocklist("1", "alice", "abuse", "admin", "2026-01-01T00:00:00+00:00")
        assert await repo.is_blocklisted("1") is True
        row = await repo.get_blocklist("1")
        assert row is not None
        assert row["username"] == "alice"
        assert row["reason"] == "abuse"
        assert row["added_by"] == "admin"

        await repo.add_blocklist("1", "alice2", "new", "admin2", "2026-01-02T00:00:00+00:00")
        row = await repo.get_blocklist("1")
        assert row is not None
        assert row["reason"] == "new"
        await repo.add_blocklist("2", "bob", None, None, "2026-01-03T00:00:00+00:00")
        listed = await repo.list_blocklist()
        assert [r["discord_user_id"] for r in listed] == ["1", "2"]

        assert await repo.remove_blocklist("1") is True
        assert await repo.remove_blocklist("1") is False
        assert await repo.is_blocklisted("1") is False
        assert len(await repo.list_blocklist()) == 1
    finally:
        await repo.close()


async def test_events_insert_and_get(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        event = Event(
            id="evt_1",
            type="user.mapped",
            created_at="2026-01-01T00:00:00+00:00",
            data={"discord": {"id": 42}, "username": "alice"},
        )
        await repo.insert_event(event)
        row = await repo.get_event("evt_1")
        assert row is not None
        assert row["type"] == "user.mapped"
        assert row["discord_user_id"] == "42"
        assert json.loads(row["payload"]) == {"discord": {"id": 42}, "username": "alice"}

        event2 = Event(
            id="evt_2",
            type="member.left",
            created_at="2026-01-01T00:00:00+00:00",
            data={"discord_user_id": "99"},
        )
        await repo.insert_event(event2)
        row2 = await repo.get_event("evt_2")
        assert row2 is not None and row2["discord_user_id"] == "99"
        assert await repo.get_event("missing") is None
    finally:
        await repo.close()


async def test_webhook_outbox_enqueue_claim_and_attempts(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        first = await repo.enqueue_delivery(
            event_id="evt_1",
            hook_name="hook1",
            url="https://hook.test/1",
            method="POST",
            headers_json={"Authorization": "Bearer x"},
            body={"hello": "world"},
            max_attempts=3,
            next_attempt_at="2026-01-01T00:00:00+00:00",
        )
        second = await repo.enqueue_delivery(
            event_id="evt_2",
            hook_name="hook2",
            url="https://hook.test/2",
            method="POST",
            headers_json='{"X-Test": "1"}',
            body="raw-body",
            max_attempts=5,
            next_attempt_at="2026-01-01T01:00:00+00:00",
        )
        third = await repo.enqueue_delivery(
            event_id="evt_3",
            hook_name="hook3",
            url="https://hook.test/3",
            method="GET",
            headers_json=None,
            body=b"bytes-body",
            max_attempts=1,
            next_attempt_at=None,
        )
        assert [first, second, third] == [1, 2, 3]

        pending = await repo.list_pending_deliveries()
        assert len(pending) == 3
        by_id = {row["id"]: row for row in pending}
        assert json.loads(by_id[first]["headers"]) == {"Authorization": "Bearer x"}
        assert by_id[first]["body"] == '{"hello": "world"}'
        assert by_id[second]["headers"] == '{"X-Test": "1"}'
        assert by_id[second]["body"] == "raw-body"
        assert by_id[third]["headers"] == "{}"
        assert by_id[third]["body"] == "bytes-body"

        due = await repo.claim_due_deliveries("2026-01-01T00:30:00+00:00")
        # third has NULL next_attempt_at; ORDER BY puts NULL first in SQLite.
        assert {row["id"] for row in due} == {1, 3}
        assert all(row["status"] == "delivering" for row in due)
        # Claimed rows are in-flight and cannot be claimed by another worker.
        assert await repo.claim_due_deliveries("2026-01-01T00:30:00+00:00") == []
        assert await repo.list_pending_deliveries() == [
            row for row in pending if row["id"] == second
        ]

        await repo.record_delivery_attempt(
            first,
            attempts=1,
            status="delivered",
            last_status=200,
            last_error=None,
            next_attempt_at=None,
            delivered_at="2026-01-01T00:30:05+00:00",
        )
        async with repo.transaction() as conn:
            cursor = await conn.execute("SELECT * FROM webhook_outbox WHERE id = ?", (first,))
            row = dict(await cursor.fetchone())
        assert row["attempts"] == 1
        assert row["status"] == "delivered"
        assert row["last_status"] == 200
        assert row["delivered_at"] == "2026-01-01T00:30:05+00:00"
        assert row["next_attempt_at"] is None

        # A delivering row that fails a retryable attempt returns to pending.
        await repo.record_delivery_attempt(
            third,
            attempts=1,
            status="pending",
            last_status=500,
            last_error="server error",
            next_attempt_at="2026-01-01T01:15:00+00:00",
        )
        due_again = await repo.claim_due_deliveries("2026-01-01T01:10:00+00:00")
        assert {row["id"] for row in due_again} == {second}
        assert all(row["status"] == "delivering" for row in due_again)
        assert await repo.claim_due_deliveries("2026-01-01T01:10:00+00:00") == []
        due_later = await repo.claim_due_deliveries("2026-01-01T01:20:00+00:00")
        assert {row["id"] for row in due_later} == {third}

        await repo.record_delivery_attempt(
            second,
            attempts=1,
            status="failed",
            last_status=500,
            last_error="gave up",
        )
        assert await repo.list_pending_deliveries() == []
        async with repo.transaction() as conn:
            cursor = await conn.execute("SELECT status FROM webhook_outbox WHERE id = ?", (third,))
            assert dict(await cursor.fetchone())["status"] == "delivering"
    finally:
        await repo.close()


async def test_claim_due_deliveries_respects_limit_and_recovers_delivering(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        ids = [
            await repo.enqueue_delivery(
                event_id=f"evt_{i}",
                hook_name=f"hook{i}",
                url=f"https://hook.test/{i}",
                method="POST",
                headers_json={},
                body="{}",
                max_attempts=2,
                next_attempt_at="2026-01-01T00:00:00+00:00",
            )
            for i in range(3)
        ]
        first_claim = await repo.claim_due_deliveries("2026-01-01T00:00:00+00:00", limit=2)
        assert [row["id"] for row in first_claim] == ids[:2]
        assert all(row["status"] == "delivering" for row in first_claim)
        second_claim = await repo.claim_due_deliveries("2026-01-01T00:00:00+00:00", limit=2)
        assert [row["id"] for row in second_claim] == ids[2:]
        assert await repo.claim_due_deliveries("2026-01-01T00:00:00+00:00") == []

        # Startup recovery resets interrupted deliveries to pending.
        recovered_gates = await repo.recover_stale_gate_rows()
        assert recovered_gates == []
        pending = await repo.list_pending_deliveries()
        assert {row["id"] for row in pending} == set(ids)
        assert all(row["status"] == "pending" for row in pending)
    finally:
        await repo.close()


async def test_recover_stale_gate_rows_marks_failed_and_resets_delivering(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        gate_id = await repo.enqueue_delivery(
            event_id="evt_gate",
            hook_name="gate",
            url="https://hooks.test/gate",
            method="POST",
            headers_json={},
            body="{}",
            max_attempts=3,
            next_attempt_at="2026-01-01T00:00:00+00:00",
            status="gating",
        )
        delivery_id = await repo.enqueue_delivery(
            event_id="evt_delivery",
            hook_name="audit",
            url="https://hooks.test/audit",
            method="POST",
            headers_json={},
            body="{}",
            max_attempts=3,
            next_attempt_at="2026-01-01T00:00:00+00:00",
        )
        claimed = await repo.claim_due_deliveries("2026-01-01T00:00:00+00:00")
        assert [row["id"] for row in claimed] == [delivery_id]
        # The gating row is never drainable.
        assert await repo.claim_due_deliveries("2026-01-02T00:00:00+00:00") == []

        recovered = await repo.recover_stale_gate_rows()
        assert [row["id"] for row in recovered] == [gate_id]
        assert recovered[0]["status"] == "failed"
        assert recovered[0]["last_error"] == "gate interrupted by restart"
        async with repo.transaction() as conn:
            cursor = await conn.execute("SELECT * FROM webhook_outbox ORDER BY id")
            rows = [dict(r) for r in await cursor.fetchall()]
        gate_row = rows[0]
        assert gate_row["status"] == "failed"
        assert gate_row["last_error"] == "gate interrupted by restart"
        assert gate_row["next_attempt_at"] is None
        assert gate_row["delivered_at"] is None
        assert rows[1]["status"] == "pending"
        # Recovery is idempotent.
        assert await repo.recover_stale_gate_rows() == []
    finally:
        await repo.close()


async def test_concurrent_tasks_serialize_transactions_without_losing_writes(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:

        async def outer_rollback() -> None:
            with pytest.raises(RuntimeError):
                async with repo.transaction():
                    await repo.upsert_user(discord_user_id="rollback", status="pending")
                    # Nested read/write inside the same transaction reuses it.
                    assert await repo.get_user("rollback") is not None
                    await asyncio.sleep(0.01)
                    raise RuntimeError("rollback")

        async def writer(index: int) -> None:
            uid = f"u{index}"
            await repo.upsert_user(discord_user_id=uid, status="pending")
            await asyncio.sleep(0)
            await repo.create_invitation(discord_user_id=uid, status="used", wizarr_invite_id=index)
            assert await repo.get_user(uid) is not None
            await asyncio.sleep(0)

        await asyncio.gather(outer_rollback(), *(writer(i) for i in range(25)))
        users = await repo.list_users()
        assert {u["discord_user_id"] for u in users} == {f"u{i}" for i in range(25)}
        invitations = await repo.list_invitations()
        assert len(invitations) == 25
        assert {row["discord_user_id"] for row in invitations} == {f"u{i}" for i in range(25)}
        assert await repo.get_user("rollback") is None
        assert repo._tx_owner is None
    finally:
        await repo.close()


def _legacy_record(**overrides) -> dict:
    record = {
        "discord_user_id": "1",
        "discord_username": "alice",
        "discord_display_name": "Alice",
        "invite_id": 10,
        "invite_code": "code10",
        "invite_url": "https://join.test/j/code10",
        "status": "pending",
        "source": "command",
        "created_at": "2026-01-01T00:00:00+00:00",
        "used_by": None,
        "jellyfin_user_id": None,
        "seerr_user_id": None,
        "mapped_at": None,
        "error": None,
        "error_count": 0,
        "admin_notified": False,
        "channel_hidden": None,
    }
    record.update(overrides)
    return record


async def test_legacy_import_valid_renames_file(settings) -> None:
    data = {
        "invites": {
            "1": _legacy_record(),
            "2": _legacy_record(
                discord_user_id="2",
                discord_username="bob",
                discord_display_name="Bob",
                invite_id=20,
                invite_code="code20",
                invite_url="https://join.test/j/code20",
                status="mapped",
                source="auto",
                created_at="2026-01-02T00:00:00+00:00",
                used_by="bob-jf",
                jellyfin_user_id="jf-2",
                seerr_user_id=222,
                mapped_at="2026-01-02T01:00:00+00:00",
                error="previous",
                error_count=2,
                admin_notified=True,
                channel_hidden=True,
            ),
            "3": {
                "discord_username": "carol",
                "discord_display_name": "Carol",
                "status": "pending",
                "source": "manual",
                "created_at": "2026-01-03T00:00:00+00:00",
                "seerr_user_id": "333",
            },
        }
    }
    settings.legacy_state_path.write_text(json.dumps(data), encoding="utf-8")
    original = settings.legacy_state_path.read_text(encoding="utf-8")

    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        assert not settings.legacy_state_path.exists()
        migrated = settings.data_dir / "state.json.migrated"
        assert migrated.exists()
        assert migrated.read_text(encoding="utf-8") == original

        alice = await repo.get_user("1")
        assert alice is not None
        assert alice["discord_username"] == "alice"
        assert alice["status"] == "pending"
        assert alice["source"] == "command"
        assert alice["channel_hidden"] is None
        inv_alice = await repo.get_invitation("1")
        assert inv_alice is not None
        assert inv_alice["wizarr_invite_id"] == "10"
        assert inv_alice["invite_code"] == "code10"
        assert inv_alice["status"] == "pending"
        assert inv_alice["source"] == "command"

        bob = await repo.get_user("2")
        assert bob is not None
        assert bob["status"] == "mapped"
        assert bob["jellyfin_username"] == "bob-jf"
        assert bob["jellyfin_user_id"] == "jf-2"
        assert bob["seerr_user_id"] == "222"
        assert bob["error"] == "previous"
        assert bob["error_count"] == 2
        assert bob["admin_notified"] == 1
        assert bob["channel_hidden"] == 1
        inv_bob = await repo.get_invitation("2")
        assert inv_bob is not None
        assert inv_bob["status"] == "used"
        assert inv_bob["used_by"] == "bob-jf"
        assert inv_bob["used_at"] == "2026-01-02T01:00:00+00:00"

        carol = await repo.get_user("3")
        assert carol is not None
        assert carol["status"] == "mapped"  # manual source maps to mapped user
        assert carol["source"] == "manual"
        assert carol["seerr_user_id"] == "333"
        assert await repo.get_invitation("3") is None
    finally:
        await repo.close()


async def test_legacy_import_partial_and_skips_non_dicts(settings) -> None:
    data = {
        "invites": {
            "9": {"status": "pending"},
            "bad": "not-a-record",
            "10": {"discord_user_id": "10", "invite_code": "only-code"},
        }
    }
    settings.legacy_state_path.write_text(json.dumps(data), encoding="utf-8")
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        users = await repo.list_users()
        assert {u["discord_user_id"] for u in users} == {"9", "10"}
        user9 = await repo.get_user("9")
        assert user9 is not None
        assert user9["status"] == "pending"
        assert user9["created_at"]
        assert await repo.get_invitation("9") is None
        inv10 = await repo.get_invitation("10")
        assert inv10 is not None
        assert inv10["invite_code"] == "only-code"
        assert inv10["wizarr_invite_id"] is None
        assert inv10["status"] == "pending"
        assert (settings.data_dir / "state.json.migrated").exists()
    finally:
        await repo.close()


async def test_legacy_import_skips_malformed_and_duplicate_records(settings, caplog) -> None:
    data = {
        "invites": {
            "1": _legacy_record(discord_user_id="1", discord_username="first"),
            "dup": _legacy_record(discord_user_id="1", discord_username="duplicate"),
            "bad-error": _legacy_record(discord_user_id="2", error_count="abc"),
            "bad-usedby": _legacy_record(
                discord_user_id="3", used_by=["not", "scalar"], invite_id=33
            ),
            "good": _legacy_record(
                discord_user_id="4",
                discord_username="four",
                invite_id=44,
                invite_code="c44",
                invite_url="https://join.test/j/c44",
            ),
            "empty-id": _legacy_record(discord_user_id="   "),
        }
    }
    settings.legacy_state_path.write_text(json.dumps(data), encoding="utf-8")
    repo = Repository(settings.state_path)
    await repo.initialize()  # must not raise on a few malformed records
    try:
        users = {u["discord_user_id"]: u for u in await repo.list_users()}
        assert set(users) == {"1", "4"}
        assert users["1"]["discord_username"] == "first"  # later duplicate skipped
        assert users["4"]["discord_username"] == "four"
        assert await repo.get_user("2") is None
        assert await repo.get_user("3") is None
        assert await repo.get_invitation("3") is None
        invitations = await repo.list_invitations()
        assert {row["wizarr_invite_id"] for row in invitations} == {"10", "44"}
        assert (settings.data_dir / "state.json.migrated").exists()
        assert "duplicate discord user" in caplog.text
        assert "could not import legacy state record" in caplog.text
    finally:
        await repo.close()


async def test_legacy_import_is_idempotent_across_restarts(settings) -> None:
    data = {"invites": {"1": _legacy_record()}}
    settings.legacy_state_path.write_text(json.dumps(data), encoding="utf-8")
    repo = Repository(settings.state_path)
    await repo.initialize()
    await repo.close()

    # Even if a state.json appears again, the migrated marker prevents re-importing.
    settings.legacy_state_path.write_text(json.dumps(data), encoding="utf-8")
    repo2 = Repository(settings.state_path)
    await repo2.initialize()
    try:
        assert len(await repo2.list_users()) == 1
        assert len(await repo2.list_invitations()) == 1
        assert settings.legacy_state_path.exists()  # left untouched when skipping
    finally:
        await repo2.close()


async def test_empty_db_does_not_reimport_when_marker_exists(settings) -> None:
    if settings.legacy_state_path.exists():
        settings.legacy_state_path.unlink()
    repo = Repository(settings.state_path)
    await repo.initialize()
    await repo.close()
    (settings.data_dir / "state.json.migrated").write_text("old", encoding="utf-8")
    settings.legacy_state_path.write_text(
        json.dumps({"invites": {"1": _legacy_record()}}), encoding="utf-8"
    )
    repo2 = Repository(settings.state_path)
    await repo2.initialize()
    try:
        assert await repo2.list_users() == []
        assert settings.legacy_state_path.exists()
    finally:
        await repo2.close()


async def test_existing_rows_prevent_legacy_import(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        await repo.upsert_user(discord_user_id="existing", status="mapped")
        settings.legacy_state_path.write_text(
            json.dumps({"invites": {"1": _legacy_record()}}), encoding="utf-8"
        )
        await repo.close()
        repo2 = Repository(settings.state_path)
        await repo2.initialize()
        try:
            users = await repo2.list_users()
            assert [u["discord_user_id"] for u in users] == ["existing"]
            assert settings.legacy_state_path.exists()
        finally:
            await repo2.close()
    finally:
        await repo.close()


@pytest.mark.parametrize(
    "content",
    ["{not json", "[]", "{}", '{"invites": []}', ""],
)
async def test_legacy_import_malformed_starts_empty(settings, caplog, content: str) -> None:
    settings.legacy_state_path.write_text(content, encoding="utf-8")
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        assert await repo.list_users() == []
        assert await repo.list_invitations() == []
        assert (settings.data_dir / "state.json.migrated").exists()
    finally:
        await repo.close()


async def test_initialize_closes_connection_on_migration_failure(
    tmp_path: Path, monkeypatch
) -> None:
    import usherr.state as state_module

    bad_migrations = ((1, ("CREATE TABLE broken (",)),)
    monkeypatch.setattr(state_module, "MIGRATIONS", bad_migrations)
    repo = Repository(tmp_path / "bad.db")
    with pytest.raises(sqlite3.OperationalError):
        await repo.initialize()
    assert repo._conn is None
    # Can still reopen the DB file.
    connection = await aiosqlite.connect(tmp_path / "bad.db")
    await connection.close()


async def test_mark_invitations_deleted_only_non_pending(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        pending = await repo.create_invitation(
            discord_user_id="1", wizarr_invite_id="1", status="pending"
        )
        used = await repo.create_invitation(
            discord_user_id="1", wizarr_invite_id="2", status="used"
        )
        expired = await repo.create_invitation(
            discord_user_id="1", wizarr_invite_id="3", status="expired"
        )
        other = await repo.create_invitation(
            discord_user_id="2", wizarr_invite_id="4", status="used"
        )
        await repo.mark_invitations_deleted("1")
        by_id = {row["id"]: row for row in await repo.list_invitations()}
        assert by_id[pending["id"]]["status"] == "pending"
        assert by_id[used["id"]]["status"] == "deleted"
        assert by_id[expired["id"]]["status"] == "deleted"
        assert by_id[other["id"]]["status"] == "used"
    finally:
        await repo.close()


async def test_suspension_and_guestpass_compare_and_set_helpers(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        susp = await repo.upsert_active_suspension(
            discord_user_id="1",
            jellyfin_user_id="jf",
            ends_at="2026-01-01T13:00:00+00:00",
        )
        assert (
            await repo.end_suspension_if_due(
                susp["id"],
                ended_at="2026-01-01T12:00:00+00:00",
                max_ends_at="2026-01-01T12:00:00+00:00",
            )
            is False
        )
        assert await repo.get_active_suspension("1") is not None
        assert (
            await repo.end_suspension_if_due(
                susp["id"],
                ended_at="2026-01-01T13:00:00+00:00",
                max_ends_at="2026-01-01T13:00:00+00:00",
            )
            is True
        )
        assert await repo.get_active_suspension("1") is None
        assert (
            await repo.end_suspension_if_due(
                susp["id"],
                ended_at="2026-01-01T13:00:00+00:00",
                max_ends_at="2026-01-01T14:00:00+00:00",
            )
            is False
        )

        susp2 = await repo.upsert_active_suspension(
            discord_user_id="1",
            jellyfin_user_id="jf",
            ends_at="2026-01-01T15:00:00+00:00",
        )
        assert (
            await repo.end_suspension_if_active(susp2["id"], ended_at="2026-01-01T13:00:00+00:00")
            is True
        )
        assert (
            await repo.end_suspension_if_active(susp2["id"], ended_at="2026-01-01T13:00:00+00:00")
            is False
        )
        with pytest.raises(ValueError, match="status must be"):
            await repo.end_suspension_if_active(susp2["id"], ended_at="now", status="active")

        gp = await repo.upsert_active_guestpass(
            discord_user_id="2",
            duration_seconds=60,
            expires_at="2026-01-01T13:00:00+00:00",
            status="active",
        )
        assert (
            await repo.finish_guestpass_if_due(
                gp["id"],
                ended_at="2026-01-01T12:00:00+00:00",
                max_expires_at="2026-01-01T12:00:00+00:00",
            )
            is False
        )
        assert (
            await repo.finish_guestpass_if_due(
                gp["id"],
                ended_at="2026-01-01T13:00:00+00:00",
                max_expires_at="2026-01-01T13:00:00+00:00",
            )
            is True
        )
        assert (
            await repo.finish_guestpass_if_due(
                gp["id"],
                ended_at="2026-01-01T13:00:00+00:00",
                max_expires_at="2026-01-01T14:00:00+00:00",
            )
            is False
        )
        pending = await repo.upsert_active_guestpass(
            discord_user_id="3", duration_seconds=60, status="pending_redemption"
        )
        assert (
            await repo.finish_guestpass_if_due(
                pending["id"],
                ended_at="2026-01-01T13:00:00+00:00",
                max_expires_at="2027-01-01T00:00:00+00:00",
            )
            is False
        )
        with pytest.raises(ValueError, match="status must be"):
            await repo.finish_guestpass_if_due(
                gp["id"],
                ended_at="now",
                max_expires_at="now",
                status="active",
            )
    finally:
        await repo.close()


async def test_schema_v2_migration_from_v1_preserves_data(tmp_path: Path) -> None:
    db_path = tmp_path / "v1.db"
    connection = await aiosqlite.connect(db_path)
    await connection.execute(
        "CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    for statement in MIGRATIONS[0][1]:
        await connection.execute(statement)
    await connection.execute(
        "INSERT INTO schema_version (version, applied_at) VALUES (1, '2026-01-01T00:00:00+00:00')"
    )
    await connection.execute(
        "INSERT INTO users (discord_user_id, status, created_at) "
        "VALUES ('1', 'mapped', '2026-01-01T00:00:00+00:00')"
    )
    await connection.commit()
    await connection.close()

    repo = Repository(db_path)
    await repo.initialize()
    try:
        async with repo.read() as conn:
            cursor = await conn.execute("SELECT version FROM schema_version ORDER BY version")
            versions = [int(row[0]) for row in await cursor.fetchall()]
            cursor = await conn.execute("PRAGMA table_info(users)")
            user_columns = {row[1] for row in await cursor.fetchall()}
        assert versions == [1, 2, 3, 4]
        assert {"role_swapped", "channel_hidden", "locale"} <= user_columns
        assert {"settings", "webhooks", "webui_users", "webui_sessions"} <= (
            await _table_names(repo)
        )
        user = await repo.get_user("1")
        assert user is not None
        assert user["status"] == "mapped"
        assert user["role_swapped"] is None
    finally:
        await repo.close()


async def test_schema_v4_migration_adds_nullable_user_locale(tmp_path: Path) -> None:
    db_path = tmp_path / "v3.db"
    connection = await aiosqlite.connect(db_path)
    await connection.execute(
        "CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    for version, statements in MIGRATIONS[:3]:
        for statement in statements:
            await connection.execute(statement)
        await connection.execute(
            "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
            (version, "2026-01-01T00:00:00+00:00"),
        )
    await connection.execute(
        "INSERT INTO users (discord_user_id, status, created_at) "
        "VALUES ('1', 'mapped', '2026-01-01T00:00:00+00:00')"
    )
    await connection.commit()
    await connection.close()

    repo = Repository(db_path)
    await repo.initialize()
    await repo.initialize()
    try:
        async with repo.read() as conn:
            cursor = await conn.execute("SELECT version FROM schema_version ORDER BY version")
            versions = [int(row[0]) for row in await cursor.fetchall()]
            cursor = await conn.execute("PRAGMA table_info(users)")
            user_columns = {row[1] for row in await cursor.fetchall()}
        assert versions == [1, 2, 3, 4]
        assert "locale" in user_columns
        user = await repo.get_user("1")
        assert user is not None
        assert user["locale"] is None
        assert await repo.set_user_locale("1", "de-DE") is True
        updated = await repo.get_user("1")
        assert updated is not None and updated["locale"] == "de-DE"
    finally:
        await repo.close()


async def test_set_user_locale_updates_only_existing_changed_rows(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        await repo.upsert_user(discord_user_id="1", status="pending")
        user = await repo.get_user("1")
        assert user is not None
        assert user["locale"] is None

        assert await repo.set_user_locale("1", "  de-DE  ") is True
        updated = await repo.get_user("1")
        assert updated is not None and updated["locale"] == "de-DE"

        # Same value: no update, no error.
        assert await repo.set_user_locale("1", "de-DE") is False

        # Missing user: UPDATE-only helper must not create a row.
        assert await repo.set_user_locale("missing", "de-DE") is False
        assert await repo.get_user("missing") is None
        assert [row["discord_user_id"] for row in await repo.list_users()] == ["1"]

        # Empty or non-string locales are ignored without raising.
        assert await repo.set_user_locale("1", "   ") is False
        assert await repo.set_user_locale("1", None) is False
        current = await repo.get_user("1")
        assert current is not None and current["locale"] == "de-DE"
    finally:
        await repo.close()


async def test_settings_crud_bulk_and_delete(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        assert await repo.get_setting("discord.token") is None
        assert await repo.list_settings() == []
        assert await repo.get_settings_map() == {}

        created = await repo.set_setting("discord.token", '"secret"', encrypted=1, source="ui")
        assert created["key"] == "discord.token"
        assert created["value"] == '"secret"'
        assert created["encrypted"] == 1
        assert created["source"] == "ui"
        assert created["updated_at"]

        updated = await repo.set_setting(
            "discord.token", '"rotated"', encrypted=False, source="env"
        )
        assert updated["value"] == '"rotated"'
        assert updated["encrypted"] == 0
        assert updated["source"] == "env"

        await repo.set_settings_bulk(
            [
                {"key": "wizarr.url", "value": '"http://wizarr"', "source": "env"},
                {
                    "key": "jellyfin.api_key",
                    "value": "ciphertext",
                    "encrypted": True,
                    "source": "ui",
                },
            ]
        )
        await repo.set_settings_bulk([])
        rows = await repo.get_settings_map()
        assert set(rows) == {"discord.token", "wizarr.url", "jellyfin.api_key"}
        assert rows["wizarr.url"]["source"] == "env"
        assert rows["wizarr.url"]["encrypted"] == 0
        assert rows["jellyfin.api_key"]["encrypted"] == 1
        assert [row["key"] for row in await repo.list_settings()] == [
            "discord.token",
            "jellyfin.api_key",
            "wizarr.url",
        ]

        assert await repo.delete_setting("discord.token") is True
        assert await repo.delete_setting("discord.token") is False
        assert await repo.get_setting("discord.token") is None
        assert set(await repo.get_settings_map()) == {"wizarr.url", "jellyfin.api_key"}
    finally:
        await repo.close()


async def test_webhooks_crud_and_validation(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        assert await repo.list_webhooks() == []
        created = await repo.create_webhook(
            name="audit",
            url="https://hooks.test/audit",
            events=["user.mapped", "invite.created"],
            headers={"X-Token": "secret"},
            payload={"ok": True},
            enabled="yes",
            gate="0",
            timeout_seconds="15",
            retries="3",
        )
        assert created["id"] == 1
        assert created["name"] == "audit"
        assert created["enabled"] == 1
        assert created["gate"] == 0
        assert created["timeout_seconds"] == 15
        assert created["retries"] == 3
        assert json.loads(created["events"]) == ["user.mapped", "invite.created"]
        assert json.loads(created["headers"]) == {"X-Token": "secret"}
        assert json.loads(created["payload"]) == {"ok": True}
        assert created["method"] == "POST"
        assert created["gate_failure"] == "block"
        assert created["secret"] is None
        assert created["created_at"] == created["updated_at"]

        second = await repo.create_webhook(name="disabled", url="https://hooks.test/off")
        assert second["id"] == 2
        assert second["enabled"] == 1

        assert (await repo.get_webhook(1))["name"] == "audit"
        assert await repo.get_webhook(999) is None
        assert (await repo.get_webhook_by_name("audit"))["id"] == 1
        assert await repo.get_webhook_by_name("missing") is None
        assert [row["id"] for row in await repo.list_webhooks()] == [1, 2]

        updated = await repo.update_webhook(
            1,
            enabled="off",
            gate="true",
            events="[]",
            headers=None,
            payload=None,
            method="PUT",
            gate_failure="continue",
            secret="s3cr3t",
        )
        assert updated is not None
        assert updated["enabled"] == 0
        assert updated["gate"] == 1
        assert updated["events"] == "[]"
        assert updated["headers"] == "{}"
        assert updated["payload"] is None
        assert updated["method"] == "PUT"
        assert updated["gate_failure"] == "continue"
        assert updated["secret"] == "s3cr3t"
        assert updated["updated_at"] >= created["updated_at"]

        assert [row["id"] for row in await repo.list_webhooks(enabled_only=True)] == [2]
        assert await repo.update_webhook(999, name="missing") is None

        assert await repo.delete_webhook(1) is True
        assert await repo.delete_webhook(1) is False
        assert await repo.get_webhook(1) is None
        assert [row["id"] for row in await repo.list_webhooks()] == [2]

        with pytest.raises(ValueError, match="webhook name is required"):
            await repo.create_webhook(url="https://hooks.test/no-name")
        with pytest.raises(ValueError, match="unknown webhook fields"):
            await repo.create_webhook(name="bad", nope=1)
        with pytest.raises(ValueError, match="unknown webhook fields"):
            await repo.update_webhook(2, nope=1)
    finally:
        await repo.close()


async def test_webhook_bool_string_coercion_branches(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        for raw, expected in (
            ("true", 1),
            ("1", 1),
            ("on", 1),
            ("false", 0),
            ("0", 0),
            ("no", 0),
            ("", 0),
        ):
            assert repo._webhook_bool_int(raw) == expected
        assert repo._webhook_bool_int(None) == 0
        assert repo._webhook_bool_int(3) == 1
    finally:
        await repo.close()


async def test_webui_users_and_sessions_crud(settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        assert await repo.list_webui_users() == []
        assert await repo.count_webui_users() == 0
        created_first = await repo.create_first_webui_user(
            "Admin",
            "hash-1",
            ["settings:read", "webhooks:read"],
            created_at="2026-01-01T00:00:00+00:00",
        )
        assert created_first is not None
        assert created_first["created_at"] == "2026-01-01T00:00:00+00:00"
        assert await repo.create_first_webui_user("Second", "hash-2", []) is None
        user = created_first
        assert user["permissions"] == ["settings:read", "webhooks:read"]
        assert user["is_admin"] is True
        assert user["disabled"] is False
        assert await repo.count_webui_users() == 1
        assert (await repo.get_webui_user(user["id"]))["username"] == "Admin"
        assert (await repo.get_webui_user_by_username("admin"))["id"] == user["id"]
        assert await repo.get_webui_user(999) is None
        assert await repo.get_webui_user_by_username("missing") is None

        updated = await repo.update_webui_user(
            user["id"], permissions=["settings:read"], disabled=True, last_login_at="now"
        )
        assert updated is not None
        assert updated["permissions"] == ["settings:read"]
        assert updated["disabled"] is True
        assert updated["last_login_at"] == "now"
        assert await repo.update_webui_user(999, disabled=True) is None
        assert await repo.update_webui_user(user["id"]) is not None
        with pytest.raises(ValueError, match="unknown webui user fields"):
            await repo.update_webui_user(user["id"], nope=1)
        with pytest.raises(ValueError, match="unknown webui user fields"):
            await repo.update_webui_user(user["id"], is_admin=False)

        assert await repo.get_webui_session("sid-1") is None
        await repo.create_webui_session("sid-1", user["id"], "t0", "t0", "t1")
        session = await repo.get_webui_session("sid-1")
        assert session is not None and session["user_id"] == user["id"]
        await repo.touch_webui_session("sid-1", "t2", "t3")
        touched = await repo.get_webui_session("sid-1")
        assert touched is not None and touched["last_seen_at"] == "t2"
        assert touched["expires_at"] == "t3"
        assert [row["id"] for row in await repo.list_webui_users()] == [user["id"]]

        await repo.create_webui_session("sid-2", user["id"], "t0", "t0", "t1")
        assert await repo.delete_webui_sessions_for_user(user["id"], exclude_id="sid-1") == 1
        assert await repo.get_webui_session("sid-1") is not None
        assert await repo.get_webui_session("sid-2") is None
        assert await repo.delete_webui_session("sid-1") is True
        assert await repo.delete_webui_session("sid-1") is False
        await repo.create_webui_session("sid-3", user["id"], "t0", "t0", "t1")
        assert await repo.delete_webui_sessions_for_user(user["id"]) == 1
        assert await repo.delete_webui_user(user["id"]) is True
        assert await repo.delete_webui_user(user["id"]) is False
        assert await repo.count_webui_users() == 0
    finally:
        await repo.close()
