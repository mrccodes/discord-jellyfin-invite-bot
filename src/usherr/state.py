"""SQLite state repository with forward migrations and legacy state.json import."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite

from .models import Event

log = logging.getLogger("usherr.state")

_NO_TASK = object()
_OUTBOX_STATUSES = frozenset({"pending", "delivering", "delivered", "failed", "gating"})


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


_MIGRATION_1: tuple[str, ...] = (
    """
    CREATE TABLE users (
        discord_user_id TEXT PRIMARY KEY,
        discord_username TEXT,
        discord_display_name TEXT,
        status TEXT NOT NULL,
        source TEXT,
        jellyfin_user_id TEXT,
        jellyfin_username TEXT,
        seerr_user_id TEXT,
        created_at TEXT NOT NULL,
        mapped_at TEXT,
        error TEXT,
        error_count INTEGER NOT NULL DEFAULT 0,
        admin_notified INTEGER NOT NULL DEFAULT 0,
        channel_hidden INTEGER,
        kicked_at TEXT,
        kicked_by TEXT,
        kick_reason TEXT
    )
    """,
    """
    CREATE TABLE invitations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        discord_user_id TEXT NOT NULL,
        wizarr_invite_id TEXT,
        invite_code TEXT,
        invite_url TEXT,
        label TEXT,
        status TEXT NOT NULL,
        source TEXT,
        created_at TEXT NOT NULL,
        expires_at TEXT,
        used_at TEXT,
        used_by TEXT,
        is_guestpass INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX idx_users_status ON users(status)",
    "CREATE INDEX idx_invitations_user ON invitations(discord_user_id)",
    "CREATE INDEX idx_invitations_status ON invitations(status)",
    "CREATE INDEX idx_invitations_wizarr_id ON invitations(wizarr_invite_id)",
    (
        "CREATE UNIQUE INDEX uq_invitations_pending_user "
        "ON invitations(discord_user_id) WHERE status = 'pending'"
    ),
    """
    CREATE TABLE suspensions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        discord_user_id TEXT NOT NULL,
        jellyfin_user_id TEXT,
        starts_at TEXT NOT NULL,
        ends_at TEXT NOT NULL,
        reason TEXT,
        created_by TEXT,
        original_disabled INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',
        ended_at TEXT
    )
    """,
    "CREATE INDEX idx_suspensions_user ON suspensions(discord_user_id)",
    "CREATE INDEX idx_suspensions_status ON suspensions(status)",
    (
        "CREATE UNIQUE INDEX uq_suspensions_active_user "
        "ON suspensions(discord_user_id) WHERE status = 'active'"
    ),
    """
    CREATE TABLE guestpasses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        discord_user_id TEXT NOT NULL,
        jellyfin_user_id TEXT,
        duration_seconds INTEGER NOT NULL,
        expires_at TEXT,
        action TEXT NOT NULL DEFAULT 'disable',
        status TEXT NOT NULL,
        created_by TEXT,
        created_at TEXT NOT NULL,
        ended_at TEXT
    )
    """,
    "CREATE INDEX idx_guestpasses_user ON guestpasses(discord_user_id)",
    "CREATE INDEX idx_guestpasses_status ON guestpasses(status)",
    (
        "CREATE UNIQUE INDEX uq_guestpasses_open_user "
        "ON guestpasses(discord_user_id) "
        "WHERE status IN ('active', 'pending_redemption')"
    ),
    """
    CREATE TABLE blocklist (
        discord_user_id TEXT PRIMARY KEY,
        username TEXT,
        reason TEXT,
        added_by TEXT,
        added_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE events (
        id TEXT PRIMARY KEY,
        type TEXT NOT NULL,
        discord_user_id TEXT,
        payload TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_events_type ON events(type)",
    "CREATE INDEX idx_events_user ON events(discord_user_id)",
    """
    CREATE TABLE webhook_outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id TEXT NOT NULL,
        hook_name TEXT NOT NULL,
        url TEXT NOT NULL,
        method TEXT NOT NULL,
        headers TEXT NOT NULL,
        body TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL,
        next_attempt_at TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        last_status INTEGER,
        last_error TEXT,
        created_at TEXT NOT NULL,
        delivered_at TEXT
    )
    """,
    ("CREATE INDEX idx_webhook_outbox_status_next ON webhook_outbox(status, next_attempt_at)"),
)

_MIGRATION_2: tuple[str, ...] = (
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT,
        encrypted INTEGER NOT NULL DEFAULT 0,
        source TEXT NOT NULL DEFAULT 'ui',
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE webhooks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        enabled INTEGER NOT NULL DEFAULT 1,
        url TEXT NOT NULL,
        method TEXT NOT NULL DEFAULT 'POST',
        events TEXT NOT NULL,
        headers TEXT NOT NULL DEFAULT '{}',
        secret TEXT,
        timeout_seconds INTEGER NOT NULL DEFAULT 20,
        retries INTEGER NOT NULL DEFAULT 5,
        gate INTEGER NOT NULL DEFAULT 0,
        gate_failure TEXT NOT NULL DEFAULT 'block',
        payload TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    "ALTER TABLE users ADD COLUMN role_swapped INTEGER",
    "CREATE INDEX idx_webhooks_enabled ON webhooks(enabled)",
)

_MIGRATION_3: tuple[str, ...] = (
    """
    CREATE TABLE webui_users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        permissions TEXT NOT NULL DEFAULT '[]',
        is_admin INTEGER NOT NULL DEFAULT 0,
        disabled INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        last_login_at TEXT
    )
    """,
    "CREATE UNIQUE INDEX uq_webui_users_username_ci ON webui_users(lower(username))",
    """
    CREATE TABLE webui_sessions (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    )
    """,
)

_MIGRATION_4: tuple[str, ...] = ("ALTER TABLE users ADD COLUMN locale TEXT",)

MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (1, _MIGRATION_1),
    (2, _MIGRATION_2),
    (3, _MIGRATION_3),
    (4, _MIGRATION_4),
)

_USER_COLUMNS: tuple[str, ...] = (
    "discord_user_id",
    "discord_username",
    "discord_display_name",
    "status",
    "source",
    "jellyfin_user_id",
    "jellyfin_username",
    "seerr_user_id",
    "created_at",
    "mapped_at",
    "error",
    "error_count",
    "admin_notified",
    "channel_hidden",
    "role_swapped",
    "kicked_at",
    "kicked_by",
    "kick_reason",
    "locale",
)
_USER_UPDATABLE = frozenset(_USER_COLUMNS) - {"discord_user_id"}

_INVITATION_COLUMNS: tuple[str, ...] = (
    "discord_user_id",
    "wizarr_invite_id",
    "invite_code",
    "invite_url",
    "label",
    "status",
    "source",
    "created_at",
    "expires_at",
    "used_at",
    "used_by",
    "is_guestpass",
)
_INVITATION_UPDATABLE = frozenset(_INVITATION_COLUMNS) - {"discord_user_id"}

_SUSPENSION_UPDATABLE = frozenset(
    {
        "jellyfin_user_id",
        "starts_at",
        "ends_at",
        "reason",
        "created_by",
        "original_disabled",
    }
)

_GUESTPASS_UPDATABLE = frozenset(
    {
        "jellyfin_user_id",
        "duration_seconds",
        "expires_at",
        "action",
        "status",
        "created_by",
        "created_at",
    }
)

_WEBHOOK_UPDATABLE = frozenset(
    {
        "name",
        "enabled",
        "url",
        "method",
        "events",
        "headers",
        "secret",
        "timeout_seconds",
        "retries",
        "gate",
        "gate_failure",
        "payload",
    }
)


def _as_bool_int(value: Any) -> int:
    return int(bool(value))


# is_admin is intentionally immutable after account creation.
_WEBUI_USER_UPDATABLE = frozenset(
    {
        "username",
        "password_hash",
        "permissions",
        "disabled",
        "last_login_at",
    }
)


def _permissions_list(permissions: Sequence[str] | str) -> list[str]:
    if isinstance(permissions, str):
        parsed = json.loads(permissions)
        return [str(item) for item in parsed]
    return [str(item) for item in permissions]


def _normalize_webui_user(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    raw_permissions = out.get("permissions")
    permissions: list[str] = []
    if isinstance(raw_permissions, str) and raw_permissions.strip():
        try:
            parsed = json.loads(raw_permissions)
        except (TypeError, ValueError):
            parsed = []
        if isinstance(parsed, list):
            permissions = [str(item) for item in parsed]
    elif isinstance(raw_permissions, list):
        permissions = [str(item) for item in raw_permissions]
    out["permissions"] = permissions
    out["is_admin"] = bool(out.get("is_admin"))
    out["disabled"] = bool(out.get("disabled"))
    return out


class Repository:
    """Async SQLite repository for all usherr state."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.legacy_path = self.path.parent / "state.json"
        self.migrated_path = self.path.parent / "state.json.migrated"
        self._conn: aiosqlite.Connection | None = None
        self._tx_lock = asyncio.Lock()
        self._tx_owner: object | None = None
        self._webhook_snapshot: list[dict[str, Any]] | None = None

    # ---- connection / lifecycle ----

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Repository is not initialized")
        return self._conn

    async def initialize(self) -> None:
        if self._conn is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self.path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        self._conn = conn
        try:
            await conn.execute("PRAGMA journal_mode=WAL")
            await conn.execute("PRAGMA busy_timeout=5000")
            await conn.execute("PRAGMA foreign_keys=ON")
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version ("
                "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            async with self.transaction() as tx:
                cursor = await tx.execute("SELECT version FROM schema_version")
                rows = await cursor.fetchall()
                await cursor.close()
                applied = {int(row[0]) for row in rows}
                for version, statements in MIGRATIONS:
                    if version in applied:
                        continue
                    for statement in statements:
                        await tx.execute(statement)
                    await tx.execute(
                        "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                        (version, _now_iso()),
                    )
            await self._migrate_legacy()
        except BaseException:
            self._conn = None
            await conn.close()
            raise

    async def close(self) -> None:
        conn = self._conn
        self._conn = None
        self._tx_owner = None
        if conn is not None:
            await conn.close()

    @staticmethod
    def _current_owner() -> object:
        task = asyncio.current_task()
        return task if task is not None else _NO_TASK

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """Run a write transaction, serialized across tasks.

        Only the outermost transaction for the owning task acquires the lock and
        issues BEGIN/COMMIT/ROLLBACK; nested calls in the same task reuse the
        active transaction without touching the lock or owner state.
        """
        conn = self._require_conn()
        owner = self._current_owner()
        if self._tx_owner is owner:
            yield conn
            return
        async with self._tx_lock:
            await conn.execute("BEGIN IMMEDIATE")
            self._tx_owner = owner
            try:
                yield conn
            except BaseException:
                try:
                    await conn.execute("ROLLBACK")
                except Exception:  # pragma: no cover - only when sqlite already rolled back
                    log.exception("rollback failed")
                raise
            else:
                try:
                    await conn.execute("COMMIT")
                except BaseException:
                    try:
                        await conn.execute("ROLLBACK")
                    except Exception:  # pragma: no cover - only when sqlite already rolled back
                        log.exception("rollback failed after commit failure")
                    raise
            finally:
                self._tx_owner = None

    @asynccontextmanager
    async def read(self) -> AsyncIterator[aiosqlite.Connection]:
        """Serialize a read against writes without opening a write transaction."""
        conn = self._require_conn()
        owner = self._current_owner()
        if self._tx_owner is owner:
            yield conn
            return
        async with self._tx_lock:
            yield conn

    @staticmethod
    async def _fetchone(
        conn: aiosqlite.Connection, sql: str, params: Sequence[Any] = ()
    ) -> dict[str, Any] | None:
        cursor = await conn.execute(sql, params)
        row = await cursor.fetchone()
        await cursor.close()
        return dict(row) if row is not None else None

    @staticmethod
    async def _fetchall(
        conn: aiosqlite.Connection, sql: str, params: Sequence[Any] = ()
    ) -> list[dict[str, Any]]:
        cursor = await conn.execute(sql, params)
        rows = await cursor.fetchall()
        await cursor.close()
        return [dict(row) for row in rows]

    # ---- legacy migration ----

    async def _migrate_legacy(self) -> None:
        if self.migrated_path.exists():
            return
        if not self.legacy_path.exists():
            return
        if await self._has_legacy_target_rows():
            return
        try:
            raw = self.legacy_path.read_text("utf-8")
            data = json.loads(raw)
        except Exception:
            log.exception("could not read legacy state %s, starting empty", self.legacy_path)
            self._rename_legacy()
            return
        if not isinstance(data, dict) or not isinstance(data.get("invites"), dict):
            log.error("legacy state %s has unexpected shape, starting empty", self.legacy_path)
            self._rename_legacy()
            return
        invites: dict[str, Any] = data["invites"]
        imported = 0
        async with self.transaction() as conn:
            if await self._has_legacy_target_rows(conn):
                return
            seen_uids: set[str] = set()
            for key, rec in invites.items():
                if not isinstance(rec, dict):
                    log.warning("legacy state record %r is not an object, skipping", key)
                    continue
                raw_uid = rec.get("discord_user_id") or key
                uid = str(raw_uid).strip()
                if not uid:
                    log.warning("legacy state record %r has no discord_user_id, skipping", key)
                    continue
                if uid in seen_uids:
                    log.warning(
                        "legacy state has duplicate discord user %s, skipping later record",
                        uid,
                    )
                    continue
                await conn.execute("SAVEPOINT legacy_record")
                try:
                    await self._import_legacy_record(conn, uid, rec)
                except Exception:
                    log.exception("could not import legacy state record %s, skipping", uid)
                    await conn.execute("ROLLBACK TO SAVEPOINT legacy_record")
                    await conn.execute("RELEASE SAVEPOINT legacy_record")
                    continue
                await conn.execute("RELEASE SAVEPOINT legacy_record")
                seen_uids.add(uid)
                imported += 1
        # Only rename after the import transaction has committed successfully.
        self._rename_legacy()
        log.info("imported %d legacy state record(s) from %s", imported, self.legacy_path.name)

    async def _has_legacy_target_rows(self, conn: aiosqlite.Connection | None = None) -> bool:
        if conn is None:
            async with self.read() as tx:
                return await self._has_legacy_target_rows(tx)
        cursor = await conn.execute(
            "SELECT (SELECT COUNT(*) FROM users) + (SELECT COUNT(*) FROM invitations)"
        )
        row = await cursor.fetchone()
        await cursor.close()
        return bool(row and int(row[0]) > 0)

    async def _import_legacy_record(
        self, conn: aiosqlite.Connection, uid: str, rec: dict[str, Any]
    ) -> None:
        source = rec.get("source")
        old_status = str(rec.get("status") or "pending")
        user_status = "mapped" if source == "manual" else old_status
        created_at = str(rec.get("created_at") or _now_iso())
        used_by = rec.get("used_by")
        jellyfin_user_id = rec.get("jellyfin_user_id")
        seerr_user_id = rec.get("seerr_user_id")
        channel_hidden = rec.get("channel_hidden")
        user_row: dict[str, Any] = {
            "discord_user_id": uid,
            "discord_username": rec.get("discord_username"),
            "discord_display_name": rec.get("discord_display_name"),
            "status": user_status,
            "source": source,
            "jellyfin_user_id": str(jellyfin_user_id) if jellyfin_user_id is not None else None,
            "jellyfin_username": used_by,
            "seerr_user_id": str(seerr_user_id) if seerr_user_id is not None else None,
            "created_at": created_at,
            "mapped_at": rec.get("mapped_at"),
            "error": rec.get("error"),
            "error_count": int(rec.get("error_count") or 0),
            "admin_notified": _as_bool_int(rec.get("admin_notified")),
            "channel_hidden": (None if channel_hidden is None else _as_bool_int(channel_hidden)),
            "kicked_at": rec.get("kicked_at"),
            "kicked_by": rec.get("kicked_by"),
            "kick_reason": rec.get("kick_reason"),
        }
        user_cols = list(user_row)
        user_placeholders = ",".join("?" for _ in user_cols)
        await conn.execute(
            f"INSERT INTO users ({','.join(user_cols)}) VALUES ({user_placeholders})",
            [user_row[c] for c in user_cols],
        )

        invite_id = rec.get("invite_id")
        invite_code = rec.get("invite_code")
        invite_url = rec.get("invite_url")
        if invite_id is not None or invite_code or invite_url:
            inv_status_map = {
                "pending": "pending",
                "used": "used",
                "mapped": "used",
                "expired": "expired",
                "kicked": "deleted",
                "guestpass_expired": "used",
            }
            inv_status = inv_status_map.get(old_status, "used")
            inv_row: dict[str, Any] = {
                "discord_user_id": uid,
                "wizarr_invite_id": str(invite_id) if invite_id is not None else None,
                "invite_code": invite_code,
                "invite_url": invite_url,
                "label": rec.get("label"),
                "status": inv_status,
                "source": source,
                "created_at": created_at,
                "expires_at": rec.get("expires_at"),
                "used_at": rec.get("used_at")
                or (rec.get("mapped_at") if inv_status == "used" else None),
                "used_by": used_by,
                "is_guestpass": _as_bool_int(rec.get("is_guestpass")),
            }
            inv_cols = list(inv_row)
            inv_placeholders = ",".join("?" for _ in inv_cols)
            await conn.execute(
                f"INSERT INTO invitations ({','.join(inv_cols)}) VALUES ({inv_placeholders})",
                [inv_row[c] for c in inv_cols],
            )

    def _rename_legacy(self) -> None:
        try:
            self.legacy_path.replace(self.migrated_path)
        except OSError:
            log.exception("could not rename legacy state %s", self.legacy_path)

    # ---- users ----

    async def upsert_user(self, **fields: Any) -> dict[str, Any]:
        raw_uid = fields.get("discord_user_id")
        if raw_uid is None or str(raw_uid).strip() == "":
            raise ValueError("discord_user_id is required")
        uid = str(raw_uid).strip()
        provided = {k: v for k, v in fields.items() if k != "discord_user_id"}
        unknown = set(provided) - _USER_UPDATABLE
        if unknown:
            raise ValueError(f"unknown user fields: {sorted(unknown)}")
        if "admin_notified" in provided:
            provided["admin_notified"] = _as_bool_int(provided["admin_notified"])
        if "channel_hidden" in provided:
            value = provided["channel_hidden"]
            provided["channel_hidden"] = None if value is None else _as_bool_int(value)
        if "role_swapped" in provided:
            value = provided["role_swapped"]
            provided["role_swapped"] = None if value is None else _as_bool_int(value)
        if "error_count" in provided:
            provided["error_count"] = int(provided["error_count"] or 0)
        for key in ("jellyfin_user_id", "seerr_user_id"):
            if key in provided and provided[key] is not None:
                provided[key] = str(provided[key])

        async with self.transaction() as conn:
            existing = await self._fetchone(
                conn, "SELECT * FROM users WHERE discord_user_id = ?", (uid,)
            )
            if existing is None:
                row: dict[str, Any] = {
                    "discord_user_id": uid,
                    "status": "pending",
                    "created_at": _now_iso(),
                    "error_count": 0,
                    "admin_notified": 0,
                }
                row.update(provided)
                cols = list(row)
                placeholders = ",".join("?" for _ in cols)
                await conn.execute(
                    f"INSERT INTO users ({','.join(cols)}) VALUES ({placeholders})",
                    [row[c] for c in cols],
                )
            elif provided:
                assignments = ", ".join(f"{col} = ?" for col in provided)
                await conn.execute(
                    f"UPDATE users SET {assignments} WHERE discord_user_id = ?",
                    [*provided.values(), uid],
                )
            result = await self._fetchone(
                conn, "SELECT * FROM users WHERE discord_user_id = ?", (uid,)
            )
            assert result is not None
            return result

    async def get_user(self, discord_user_id: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(
                conn, "SELECT * FROM users WHERE discord_user_id = ?", (str(discord_user_id),)
            )

    async def list_users(self, statuses: Sequence[str] | None = None) -> list[dict[str, Any]]:
        async with self.read() as conn:
            if statuses is None:
                return await self._fetchall(
                    conn, "SELECT * FROM users ORDER BY created_at, discord_user_id"
                )
            values = [str(s) for s in statuses]
            if not values:
                return []
            placeholders = ",".join("?" for _ in values)
            return await self._fetchall(
                conn,
                f"SELECT * FROM users WHERE status IN ({placeholders}) "
                "ORDER BY created_at, discord_user_id",
                values,
            )

    async def set_user_locale(self, discord_user_id: str, locale: str | None) -> bool:
        """Update an existing user's remembered locale; never creates rows.

        Issues the UPDATE only when the stored value differs from ``locale``.
        Returns ``True`` when a row was actually updated.
        """
        if not isinstance(locale, str):
            return False
        value = locale.strip()
        if not value:
            return False
        uid = str(discord_user_id)
        async with self.transaction() as conn:
            existing = await self._fetchone(
                conn, "SELECT locale FROM users WHERE discord_user_id = ?", (uid,)
            )
            if existing is None or existing.get("locale") == value:
                return False
            await conn.execute(
                "UPDATE users SET locale = ? WHERE discord_user_id = ?",
                (value, uid),
            )
            return True

    # ---- invitations ----

    async def create_invitation(self, **fields: Any) -> dict[str, Any]:
        raw_uid = fields.get("discord_user_id")
        if raw_uid is None or str(raw_uid).strip() == "":
            raise ValueError("discord_user_id is required")
        uid = str(raw_uid).strip()
        provided = {k: v for k, v in fields.items() if k != "discord_user_id"}
        unknown = set(provided) - _INVITATION_UPDATABLE
        if unknown:
            raise ValueError(f"unknown invitation fields: {sorted(unknown)}")
        if "is_guestpass" in provided:
            provided["is_guestpass"] = _as_bool_int(provided["is_guestpass"])
        if "wizarr_invite_id" in provided and provided["wizarr_invite_id"] is not None:
            provided["wizarr_invite_id"] = str(provided["wizarr_invite_id"])
        status = str(provided.get("status") or "pending")
        provided["status"] = status

        async with self.transaction() as conn:
            if status == "pending":
                await conn.execute(
                    "UPDATE invitations SET status = 'deleted' "
                    "WHERE discord_user_id = ? AND status = 'pending'",
                    (uid,),
                )
            row: dict[str, Any] = {
                "discord_user_id": uid,
                "status": "pending",
                "created_at": _now_iso(),
                "is_guestpass": 0,
            }
            row.update(provided)
            cols = list(row)
            placeholders = ",".join("?" for _ in cols)
            cursor = await conn.execute(
                f"INSERT INTO invitations ({','.join(cols)}) VALUES ({placeholders})",
                [row[c] for c in cols],
            )
            new_id = cursor.lastrowid
            await cursor.close()
            inserted = await self._fetchone(
                conn, "SELECT * FROM invitations WHERE id = ?", (new_id,)
            )
            assert inserted is not None
            return inserted

    @staticmethod
    def _prepare_invitation_update(fields: dict[str, Any]) -> dict[str, Any]:
        provided = dict(fields)
        unknown = set(provided) - _INVITATION_UPDATABLE
        if unknown:
            raise ValueError(f"unknown invitation fields: {sorted(unknown)}")
        if "is_guestpass" in provided:
            provided["is_guestpass"] = _as_bool_int(provided["is_guestpass"])
        if "wizarr_invite_id" in provided and provided["wizarr_invite_id"] is not None:
            provided["wizarr_invite_id"] = str(provided["wizarr_invite_id"])
        return provided

    @staticmethod
    async def _apply_invitation_update(
        conn: aiosqlite.Connection,
        target_id: int,
        discord_user_id: str,
        provided: dict[str, Any],
    ) -> None:
        if provided.get("status") == "pending":
            await conn.execute(
                "UPDATE invitations SET status = 'deleted' "
                "WHERE discord_user_id = ? AND status = 'pending' AND id != ?",
                (discord_user_id, target_id),
            )
        assignments = ", ".join(f"{col} = ?" for col in provided)
        await conn.execute(
            f"UPDATE invitations SET {assignments} WHERE id = ?",
            [*provided.values(), target_id],
        )

    async def update_invitation(self, discord_user_id: str, **fields: Any) -> None:
        uid = str(discord_user_id)
        provided = self._prepare_invitation_update(fields)
        if not provided:
            return
        async with self.transaction() as conn:
            target = await self._fetchone(
                conn,
                "SELECT id, discord_user_id FROM invitations "
                "WHERE discord_user_id = ? ORDER BY id DESC LIMIT 1",
                (uid,),
            )
            if target is None:
                return
            await self._apply_invitation_update(
                conn, int(target["id"]), str(target["discord_user_id"]), provided
            )

    async def update_invitation_by_id(self, invitation_id: int, **fields: Any) -> None:
        provided = self._prepare_invitation_update(fields)
        if not provided:
            return
        async with self.transaction() as conn:
            target = await self._fetchone(
                conn,
                "SELECT id, discord_user_id FROM invitations WHERE id = ?",
                (int(invitation_id),),
            )
            if target is None:
                return
            await self._apply_invitation_update(
                conn, int(target["id"]), str(target["discord_user_id"]), provided
            )

    async def mark_invitations_deleted(self, discord_user_id: str) -> None:
        async with self.transaction() as conn:
            await conn.execute(
                "UPDATE invitations SET status = 'deleted' "
                "WHERE discord_user_id = ? AND status NOT IN ('pending', 'deleted')",
                (str(discord_user_id),),
            )

    async def get_invitation(self, discord_user_id: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(
                conn,
                "SELECT * FROM invitations WHERE discord_user_id = ? "
                "ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'used' THEN 1 ELSE 2 END, "
                "id DESC LIMIT 1",
                (str(discord_user_id),),
            )

    async def get_invitation_by_id(self, invitation_id: int) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(
                conn,
                "SELECT * FROM invitations WHERE id = ?",
                (int(invitation_id),),
            )

    async def list_invitations(self, statuses: Sequence[str] | None = None) -> list[dict[str, Any]]:
        async with self.read() as conn:
            if statuses is None:
                return await self._fetchall(conn, "SELECT * FROM invitations ORDER BY id")
            values = [str(s) for s in statuses]
            if not values:
                return []
            placeholders = ",".join("?" for _ in values)
            return await self._fetchall(
                conn,
                f"SELECT * FROM invitations WHERE status IN ({placeholders}) ORDER BY id",
                values,
            )

    async def find_invitation_by_wizarr_id(self, wizarr_invite_id: Any) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(
                conn,
                "SELECT * FROM invitations WHERE wizarr_invite_id = ? ORDER BY id DESC LIMIT 1",
                (str(wizarr_invite_id),),
            )

    # ---- suspensions ----

    async def get_active_suspension(self, discord_id: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(
                conn,
                "SELECT * FROM suspensions WHERE discord_user_id = ? AND status = 'active' "
                "ORDER BY id DESC LIMIT 1",
                (str(discord_id),),
            )

    async def upsert_active_suspension(self, **fields: Any) -> dict[str, Any]:
        raw_uid = fields.get("discord_user_id")
        if raw_uid is None or str(raw_uid).strip() == "":
            raise ValueError("discord_user_id is required")
        uid = str(raw_uid).strip()
        provided = {k: v for k, v in fields.items() if k != "discord_user_id"}
        status = provided.pop("status", "active")
        if status != "active":
            raise ValueError("upsert_active_suspension requires status='active'")
        unknown = set(provided) - _SUSPENSION_UPDATABLE
        if unknown:
            raise ValueError(f"unknown suspension fields: {sorted(unknown)}")
        if "jellyfin_user_id" in provided and provided["jellyfin_user_id"] is not None:
            provided["jellyfin_user_id"] = str(provided["jellyfin_user_id"])
        if "original_disabled" in provided:
            provided["original_disabled"] = _as_bool_int(provided["original_disabled"])

        async with self.transaction() as conn:
            existing = await self._fetchone(
                conn,
                "SELECT * FROM suspensions WHERE discord_user_id = ? AND status = 'active' "
                "ORDER BY id DESC LIMIT 1",
                (uid,),
            )
            if existing is None:
                if not provided.get("ends_at"):
                    raise ValueError("ends_at is required to create a suspension")
                row: dict[str, Any] = {
                    "discord_user_id": uid,
                    "starts_at": _now_iso(),
                    "original_disabled": 0,
                    "status": "active",
                    "ended_at": None,
                }
                row.update(provided)
                cols = list(row)
                placeholders = ",".join("?" for _ in cols)
                cursor = await conn.execute(
                    f"INSERT INTO suspensions ({','.join(cols)}) VALUES ({placeholders})",
                    [row[c] for c in cols],
                )
                new_id = cursor.lastrowid
                await cursor.close()
                result = await self._fetchone(
                    conn, "SELECT * FROM suspensions WHERE id = ?", (new_id,)
                )
            else:
                target_id = int(existing["id"])
                if provided:
                    assignments = ", ".join(f"{col} = ?" for col in provided)
                    await conn.execute(
                        f"UPDATE suspensions SET {assignments} WHERE id = ?",
                        [*provided.values(), target_id],
                    )
                result = await self._fetchone(
                    conn, "SELECT * FROM suspensions WHERE id = ?", (target_id,)
                )
            assert result is not None
            return result

    async def list_active_suspensions(self) -> list[dict[str, Any]]:
        async with self.read() as conn:
            return await self._fetchall(
                conn,
                "SELECT * FROM suspensions WHERE status = 'active' ORDER BY ends_at, id",
            )

    async def end_suspension(self, suspension_id: int, *, status: str, ended_at: str) -> None:
        if status not in ("ended", "cancelled"):
            raise ValueError("status must be 'ended' or 'cancelled'")
        async with self.transaction() as conn:
            await conn.execute(
                "UPDATE suspensions SET status = ?, ended_at = ? WHERE id = ?",
                (status, ended_at, suspension_id),
            )

    async def end_suspension_if_due(
        self,
        suspension_id: int,
        *,
        ended_at: str,
        max_ends_at: str,
        status: str = "ended",
    ) -> bool:
        if status not in ("ended", "cancelled"):
            raise ValueError("status must be 'ended' or 'cancelled'")
        async with self.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE suspensions SET status = ?, ended_at = ? "
                "WHERE id = ? AND status = 'active' AND ends_at <= ?",
                (status, ended_at, suspension_id, max_ends_at),
            )
            changed = cursor.rowcount > 0
            await cursor.close()
            return changed

    async def end_suspension_if_active(
        self,
        suspension_id: int,
        *,
        ended_at: str,
        status: str = "cancelled",
    ) -> bool:
        if status not in ("ended", "cancelled"):
            raise ValueError("status must be 'ended' or 'cancelled'")
        async with self.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE suspensions SET status = ?, ended_at = ? "
                "WHERE id = ? AND status = 'active'",
                (status, ended_at, suspension_id),
            )
            changed = cursor.rowcount > 0
            await cursor.close()
            return changed

    # ---- guestpasses ----

    async def get_active_guestpass(self, discord_id: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(
                conn,
                "SELECT * FROM guestpasses WHERE discord_user_id = ? "
                "AND status IN ('active', 'pending_redemption') ORDER BY id DESC LIMIT 1",
                (str(discord_id),),
            )

    async def get_latest_guestpass(self, discord_id: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(
                conn,
                "SELECT * FROM guestpasses WHERE discord_user_id = ? ORDER BY id DESC LIMIT 1",
                (str(discord_id),),
            )

    async def upsert_active_guestpass(self, **fields: Any) -> dict[str, Any]:
        raw_uid = fields.get("discord_user_id")
        if raw_uid is None or str(raw_uid).strip() == "":
            raise ValueError("discord_user_id is required")
        uid = str(raw_uid).strip()
        provided = {k: v for k, v in fields.items() if k != "discord_user_id"}
        unknown = set(provided) - _GUESTPASS_UPDATABLE
        if unknown:
            raise ValueError(f"unknown guestpass fields: {sorted(unknown)}")
        if "jellyfin_user_id" in provided and provided["jellyfin_user_id"] is not None:
            provided["jellyfin_user_id"] = str(provided["jellyfin_user_id"])
        if "duration_seconds" in provided:
            provided["duration_seconds"] = int(provided["duration_seconds"])
        if "status" in provided and provided["status"] not in (
            "active",
            "pending_redemption",
        ):
            raise ValueError("status must be 'active' or 'pending_redemption'")

        async with self.transaction() as conn:
            open_rows = await self._fetchall(
                conn,
                "SELECT * FROM guestpasses WHERE discord_user_id = ? "
                "AND status IN ('active', 'pending_redemption') ORDER BY id DESC",
                (uid,),
            )
            if open_rows:
                target_id = int(open_rows[0]["id"])
                now = _now_iso()
                for extra in open_rows[1:]:
                    await conn.execute(
                        "UPDATE guestpasses SET status = 'cancelled', ended_at = ? WHERE id = ?",
                        (now, int(extra["id"])),
                    )
                update_fields = dict(provided)
                update_fields["ended_at"] = None
                if update_fields:
                    assignments = ", ".join(f"{col} = ?" for col in update_fields)
                    await conn.execute(
                        f"UPDATE guestpasses SET {assignments} WHERE id = ?",
                        [*update_fields.values(), target_id],
                    )
                result = await self._fetchone(
                    conn, "SELECT * FROM guestpasses WHERE id = ?", (target_id,)
                )
            else:
                if "duration_seconds" not in provided:
                    raise ValueError("duration_seconds is required to create a guestpass")
                row: dict[str, Any] = {
                    "discord_user_id": uid,
                    "duration_seconds": int(provided.pop("duration_seconds")),
                    "expires_at": None,
                    "action": "disable",
                    "status": "pending_redemption",
                    "created_at": _now_iso(),
                }
                row.update(provided)
                row["ended_at"] = None
                cols = list(row)
                placeholders = ",".join("?" for _ in cols)
                cursor = await conn.execute(
                    f"INSERT INTO guestpasses ({','.join(cols)}) VALUES ({placeholders})",
                    [row[c] for c in cols],
                )
                new_id = cursor.lastrowid
                await cursor.close()
                result = await self._fetchone(
                    conn, "SELECT * FROM guestpasses WHERE id = ?", (new_id,)
                )
            assert result is not None
            return result

    async def list_active_guestpasses(self) -> list[dict[str, Any]]:
        async with self.read() as conn:
            return await self._fetchall(
                conn,
                "SELECT * FROM guestpasses "
                "WHERE status IN ('active', 'pending_redemption') ORDER BY id",
            )

    async def finish_guestpass(self, guestpass_id: int, *, status: str, ended_at: str) -> None:
        if status not in ("expired", "cancelled"):
            raise ValueError("status must be 'expired' or 'cancelled'")
        async with self.transaction() as conn:
            await conn.execute(
                "UPDATE guestpasses SET status = ?, ended_at = ? WHERE id = ?",
                (status, ended_at, guestpass_id),
            )

    async def finish_guestpass_if_due(
        self,
        guestpass_id: int,
        *,
        ended_at: str,
        max_expires_at: str,
        status: str = "expired",
    ) -> bool:
        if status not in ("expired", "cancelled"):
            raise ValueError("status must be 'expired' or 'cancelled'")
        async with self.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE guestpasses SET status = ?, ended_at = ? "
                "WHERE id = ? AND status = 'active' "
                "AND expires_at IS NOT NULL AND expires_at <= ?",
                (status, ended_at, guestpass_id, max_expires_at),
            )
            changed = cursor.rowcount > 0
            await cursor.close()
            return changed

    async def cancel_guestpasses_for_user(self, discord_id: str, ended_at: str) -> None:
        async with self.transaction() as conn:
            await conn.execute(
                "UPDATE guestpasses SET status = 'cancelled', ended_at = ? "
                "WHERE discord_user_id = ? AND status IN ('active', 'pending_redemption')",
                (ended_at, str(discord_id)),
            )

    # ---- blocklist ----

    async def add_blocklist(
        self,
        discord_user_id: str,
        username: str | None,
        reason: str | None,
        added_by: str | None,
        added_at: str,
    ) -> None:
        async with self.transaction() as conn:
            await conn.execute(
                "INSERT INTO blocklist "
                "(discord_user_id, username, reason, added_by, added_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(discord_user_id) DO UPDATE SET "
                "username = excluded.username, reason = excluded.reason, "
                "added_by = excluded.added_by, added_at = excluded.added_at",
                (str(discord_user_id), username, reason, added_by, added_at),
            )

    async def remove_blocklist(self, discord_user_id: str) -> bool:
        async with self.transaction() as conn:
            cursor = await conn.execute(
                "DELETE FROM blocklist WHERE discord_user_id = ?",
                (str(discord_user_id),),
            )
            deleted = cursor.rowcount > 0
            await cursor.close()
            return deleted

    async def is_blocklisted(self, discord_user_id: str) -> bool:
        async with self.read() as conn:
            row = await self._fetchone(
                conn,
                "SELECT 1 AS present FROM blocklist WHERE discord_user_id = ?",
                (str(discord_user_id),),
            )
            return row is not None

    async def get_blocklist(self, discord_user_id: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(
                conn,
                "SELECT * FROM blocklist WHERE discord_user_id = ?",
                (str(discord_user_id),),
            )

    async def list_blocklist(self) -> list[dict[str, Any]]:
        async with self.read() as conn:
            return await self._fetchall(
                conn, "SELECT * FROM blocklist ORDER BY added_at, discord_user_id"
            )

    # ---- events ----

    async def insert_event(self, event: Event) -> None:
        discord_user_id: str | None = None
        discord_info = event.data.get("discord")
        if isinstance(discord_info, dict) and discord_info.get("id") is not None:
            discord_user_id = str(discord_info["id"])
        if discord_user_id is None:
            for key in ("discord_user_id", "discord_id"):
                if event.data.get(key) is not None:
                    discord_user_id = str(event.data[key])
                    break
        payload = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
        async with self.transaction() as conn:
            await conn.execute(
                "INSERT INTO events (id, type, discord_user_id, payload, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (event.id, event.type, discord_user_id, payload, event.created_at),
            )

    async def get_event(self, event_id: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(conn, "SELECT * FROM events WHERE id = ?", (event_id,))

    # ---- settings (v2) ----

    async def get_setting(self, key: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(conn, "SELECT * FROM settings WHERE key = ?", (str(key),))

    async def list_settings(self) -> list[dict[str, Any]]:
        async with self.read() as conn:
            return await self._fetchall(conn, "SELECT * FROM settings ORDER BY key")

    async def get_settings_map(self) -> dict[str, dict[str, Any]]:
        rows = await self.list_settings()
        return {str(row["key"]): row for row in rows}

    async def set_setting(
        self,
        key: str,
        value: Any,
        *,
        encrypted: int = 0,
        source: str = "ui",
    ) -> dict[str, Any]:
        now = _now_iso()
        async with self.transaction() as conn:
            await conn.execute(
                "INSERT INTO settings (key, value, encrypted, source, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "encrypted = excluded.encrypted, source = excluded.source, "
                "updated_at = excluded.updated_at",
                (str(key), value, _as_bool_int(encrypted), str(source), now),
            )
            result = await self._fetchone(conn, "SELECT * FROM settings WHERE key = ?", (str(key),))
            assert result is not None
            return result

    async def set_settings_bulk(self, entries: Sequence[dict[str, Any]]) -> None:
        if not entries:
            return
        now = _now_iso()
        async with self.transaction() as conn:
            for entry in entries:
                key = str(entry["key"])
                await conn.execute(
                    "INSERT INTO settings (key, value, encrypted, source, updated_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                    "encrypted = excluded.encrypted, source = excluded.source, "
                    "updated_at = excluded.updated_at",
                    (
                        key,
                        entry.get("value"),
                        _as_bool_int(entry.get("encrypted", 0)),
                        str(entry.get("source", "ui")),
                        now,
                    ),
                )

    async def delete_setting(self, key: str) -> bool:
        async with self.transaction() as conn:
            cursor = await conn.execute("DELETE FROM settings WHERE key = ?", (str(key),))
            deleted = cursor.rowcount > 0
            await cursor.close()
            return deleted

    # ---- webhooks (v2) ----

    async def list_webhooks(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        async with self.read() as conn:
            if enabled_only:
                return await self._fetchall(
                    conn, "SELECT * FROM webhooks WHERE enabled = 1 ORDER BY id"
                )
            rows = await self._fetchall(conn, "SELECT * FROM webhooks ORDER BY id")
        self._webhook_snapshot = [dict(row) for row in rows]
        return rows

    async def get_webhook(self, webhook_id: int) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(
                conn, "SELECT * FROM webhooks WHERE id = ?", (int(webhook_id),)
            )

    async def get_webhook_by_name(self, name: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(conn, "SELECT * FROM webhooks WHERE name = ?", (str(name),))

    @staticmethod
    def _webhook_bool_int(value: Any) -> int:
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in ("1", "true", "yes", "on"):
                return 1
            if lowered in ("0", "false", "no", "off", ""):
                return 0
        return int(bool(value))

    @staticmethod
    def _webhook_json_text(value: Any, default_text: str) -> str:
        if value is None:
            return default_text
        if isinstance(value, str):
            return value
        return json.dumps(value)

    @classmethod
    def _prepare_webhook_fields(cls, fields: dict[str, Any]) -> dict[str, Any]:
        unknown = set(fields) - _WEBHOOK_UPDATABLE
        if unknown:
            raise ValueError(f"unknown webhook fields: {sorted(unknown)}")
        prepared = dict(fields)
        if "enabled" in prepared:
            prepared["enabled"] = cls._webhook_bool_int(prepared["enabled"])
        if "gate" in prepared:
            prepared["gate"] = cls._webhook_bool_int(prepared["gate"])
        if "events" in prepared:
            prepared["events"] = cls._webhook_json_text(prepared["events"], "[]")
        if "headers" in prepared:
            prepared["headers"] = cls._webhook_json_text(prepared["headers"], "{}")
        if "payload" in prepared:
            payload = prepared["payload"]
            prepared["payload"] = (
                payload if payload is None or isinstance(payload, str) else json.dumps(payload)
            )
        if "timeout_seconds" in prepared:
            prepared["timeout_seconds"] = int(prepared["timeout_seconds"])
        if "retries" in prepared:
            prepared["retries"] = int(prepared["retries"])
        if "method" in prepared and prepared["method"] is not None:
            prepared["method"] = str(prepared["method"])
        if "gate_failure" in prepared and prepared["gate_failure"] is not None:
            prepared["gate_failure"] = str(prepared["gate_failure"])
        return prepared

    async def create_webhook(self, **fields: Any) -> dict[str, Any]:
        prepared = self._prepare_webhook_fields(fields)
        name = prepared.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("webhook name is required")
        now = _now_iso()
        row: dict[str, Any] = {
            "name": name,
            "enabled": 1,
            "url": "",
            "method": "POST",
            "events": "[]",
            "headers": "{}",
            "secret": None,
            "timeout_seconds": 20,
            "retries": 5,
            "gate": 0,
            "gate_failure": "block",
            "payload": None,
            "created_at": now,
            "updated_at": now,
        }
        row.update(prepared)
        cols = list(row)
        placeholders = ",".join("?" for _ in cols)
        async with self.transaction() as conn:
            cursor = await conn.execute(
                f"INSERT INTO webhooks ({','.join(cols)}) VALUES ({placeholders})",
                [row[col] for col in cols],
            )
            new_id = cursor.lastrowid
            await cursor.close()
            inserted = await self._fetchone(conn, "SELECT * FROM webhooks WHERE id = ?", (new_id,))
            assert inserted is not None
        if self._webhook_snapshot is not None:
            self._webhook_snapshot.append(dict(inserted))
        return inserted

    async def update_webhook(self, webhook_id: int, **fields: Any) -> dict[str, Any] | None:
        prepared = self._prepare_webhook_fields(fields)
        async with self.transaction() as conn:
            existing = await self._fetchone(
                conn, "SELECT id FROM webhooks WHERE id = ?", (int(webhook_id),)
            )
            if existing is None:
                return None
            prepared["updated_at"] = _now_iso()
            assignments = ", ".join(f"{col} = ?" for col in prepared)
            await conn.execute(
                f"UPDATE webhooks SET {assignments} WHERE id = ?",
                [*prepared.values(), int(webhook_id)],
            )
            updated = await self._fetchone(
                conn, "SELECT * FROM webhooks WHERE id = ?", (int(webhook_id),)
            )
            assert updated is not None
        if self._webhook_snapshot is not None:
            self._webhook_snapshot = [
                dict(updated) if int(row.get("id") or 0) == int(webhook_id) else row
                for row in self._webhook_snapshot
            ]
        return updated

    async def delete_webhook(self, webhook_id: int) -> bool:
        async with self.transaction() as conn:
            cursor = await conn.execute("DELETE FROM webhooks WHERE id = ?", (int(webhook_id),))
            deleted = cursor.rowcount > 0
            await cursor.close()
        if deleted and self._webhook_snapshot is not None:
            self._webhook_snapshot = [
                row for row in self._webhook_snapshot if int(row.get("id") or 0) != int(webhook_id)
            ]
        return deleted

    # ---- webhook outbox ----

    async def enqueue_delivery(
        self,
        event_id: str,
        hook_name: str,
        url: str,
        method: str,
        headers_json: Any,
        body: Any,
        max_attempts: int,
        next_attempt_at: str | None,
        status: str = "pending",
    ) -> int:
        if status not in _OUTBOX_STATUSES:
            raise ValueError(f"unknown delivery status: {status!r}")
        if isinstance(headers_json, str):
            headers_value = headers_json
        else:
            headers_value = json.dumps(headers_json if headers_json is not None else {})
        if isinstance(body, str):
            body_value = body
        elif isinstance(body, (bytes, bytearray)):
            body_value = bytes(body).decode("utf-8")
        else:
            body_value = json.dumps(body)
        async with self.transaction() as conn:
            cursor = await conn.execute(
                "INSERT INTO webhook_outbox "
                "(event_id, hook_name, url, method, headers, body, attempts, "
                "max_attempts, next_attempt_at, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
                (
                    event_id,
                    hook_name,
                    url,
                    method,
                    headers_value,
                    body_value,
                    int(max_attempts),
                    next_attempt_at,
                    status,
                    _now_iso(),
                ),
            )
            delivery_id = cursor.lastrowid
            await cursor.close()
            assert delivery_id is not None
            return int(delivery_id)

    async def claim_due_deliveries(self, now_iso: str, limit: int = 50) -> list[dict[str, Any]]:
        """Atomically claim due pending rows by moving them to ``delivering``."""
        async with self.transaction() as conn:
            rows = await self._fetchall(
                conn,
                "SELECT * FROM webhook_outbox WHERE status = 'pending' "
                "AND (next_attempt_at IS NULL OR next_attempt_at <= ?) "
                "ORDER BY next_attempt_at, id LIMIT ?",
                (now_iso, limit),
            )
            if not rows:
                return []
            ids = [int(row["id"]) for row in rows]
            placeholders = ",".join("?" for _ in ids)
            await conn.execute(
                f"UPDATE webhook_outbox SET status = 'delivering' "
                f"WHERE id IN ({placeholders}) AND status = 'pending'",
                ids,
            )
            for row in rows:
                row["status"] = "delivering"
            return rows

    async def recover_stale_gate_rows(self) -> list[dict[str, Any]]:
        """Recover rows left in-flight by a crash/restart.

        Gate rows still in ``gating`` are marked ``failed`` (returned to the
        caller so admin notices can be sent); rows in ``delivering`` are reset
        to ``pending`` so the outbox worker retries them.
        """
        async with self.transaction() as conn:
            rows = await self._fetchall(
                conn,
                "SELECT * FROM webhook_outbox WHERE status = 'gating' ORDER BY id",
            )
            if rows:
                await conn.execute(
                    "UPDATE webhook_outbox SET status = 'failed', last_error = ?, "
                    "next_attempt_at = NULL, delivered_at = NULL WHERE status = 'gating'",
                    ("gate interrupted by restart",),
                )
                for row in rows:
                    row["status"] = "failed"
                    row["last_error"] = "gate interrupted by restart"
                    row["next_attempt_at"] = None
                    row["delivered_at"] = None
            await conn.execute(
                "UPDATE webhook_outbox SET status = 'pending' WHERE status = 'delivering'"
            )
            return rows

    async def record_delivery_attempt(
        self,
        delivery_id: int,
        *,
        attempts: int,
        status: str,
        last_status: int | None,
        last_error: str | None,
        next_attempt_at: str | None = None,
        delivered_at: str | None = None,
    ) -> None:
        if status not in _OUTBOX_STATUSES:
            raise ValueError(f"unknown delivery status: {status!r}")
        async with self.transaction() as conn:
            await conn.execute(
                "UPDATE webhook_outbox SET attempts = ?, status = ?, last_status = ?, "
                "last_error = ?, next_attempt_at = ?, delivered_at = ? WHERE id = ?",
                (
                    attempts,
                    status,
                    last_status,
                    last_error,
                    next_attempt_at,
                    delivered_at,
                    delivery_id,
                ),
            )

    async def list_pending_deliveries(self) -> list[dict[str, Any]]:
        async with self.read() as conn:
            return await self._fetchall(
                conn,
                "SELECT * FROM webhook_outbox WHERE status = 'pending' "
                "ORDER BY next_attempt_at, id",
            )

    # ---- web UI users and sessions (v3) ----

    async def list_webui_users(self) -> list[dict[str, Any]]:
        async with self.read() as conn:
            rows = await self._fetchall(conn, "SELECT * FROM webui_users ORDER BY id")
        return [_normalize_webui_user(row) for row in rows]

    async def get_webui_user(self, user_id: int) -> dict[str, Any] | None:
        async with self.read() as conn:
            row = await self._fetchone(
                conn, "SELECT * FROM webui_users WHERE id = ?", (int(user_id),)
            )
        return _normalize_webui_user(row) if row is not None else None

    async def get_webui_user_by_username(self, username: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            row = await self._fetchone(
                conn,
                "SELECT * FROM webui_users WHERE lower(username) = lower(?)",
                (str(username),),
            )
        return _normalize_webui_user(row) if row is not None else None

    async def create_first_webui_user(
        self,
        username: str,
        password_hash: str,
        permissions: Sequence[str] | str,
        is_admin: bool = True,
        created_at: str | None = None,
    ) -> dict[str, Any] | None:
        """Atomically insert the first Web UI user if no users exist yet.

        The count check and insert share one serialized transaction so two
        concurrent bootstrap requests can never both succeed.
        """
        perms_list = _permissions_list(permissions)
        timestamp = created_at or _now_iso()
        async with self.transaction() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM webui_users")
            count_row = await cursor.fetchone()
            await cursor.close()
            if count_row is not None and int(count_row[0]) > 0:
                return None
            cursor = await conn.execute(
                "INSERT INTO webui_users "
                "(username, password_hash, permissions, is_admin, disabled, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    str(username),
                    str(password_hash),
                    json.dumps(perms_list),
                    _as_bool_int(is_admin),
                    0,
                    timestamp,
                ),
            )
            new_id = cursor.lastrowid
            await cursor.close()
            row = await self._fetchone(conn, "SELECT * FROM webui_users WHERE id = ?", (new_id,))
            assert row is not None
        return _normalize_webui_user(row)

    async def create_webui_user(
        self,
        username: str,
        password_hash: str,
        permissions: Sequence[str] | str,
        is_admin: bool = False,
        *,
        disabled: bool = False,
    ) -> dict[str, Any]:
        perms_list = _permissions_list(permissions)
        async with self.transaction() as conn:
            cursor = await conn.execute(
                "INSERT INTO webui_users "
                "(username, password_hash, permissions, is_admin, disabled, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    str(username),
                    str(password_hash),
                    json.dumps(perms_list),
                    _as_bool_int(is_admin),
                    _as_bool_int(disabled),
                    _now_iso(),
                ),
            )
            new_id = cursor.lastrowid
            await cursor.close()
            row = await self._fetchone(conn, "SELECT * FROM webui_users WHERE id = ?", (new_id,))
            assert row is not None
        return _normalize_webui_user(row)

    async def update_webui_user(self, user_id: int, **fields: Any) -> dict[str, Any] | None:
        unknown = set(fields) - _WEBUI_USER_UPDATABLE
        if unknown:
            raise ValueError(f"unknown webui user fields: {sorted(unknown)}")
        provided = dict(fields)
        if "permissions" in provided:
            perms = provided["permissions"]
            if isinstance(perms, str):
                provided["permissions"] = perms
            else:
                provided["permissions"] = json.dumps([str(item) for item in perms])
        for flag in ("is_admin", "disabled"):
            if flag in provided:
                provided[flag] = _as_bool_int(provided[flag])
        async with self.transaction() as conn:
            existing = await self._fetchone(
                conn, "SELECT id FROM webui_users WHERE id = ?", (int(user_id),)
            )
            if existing is None:
                return None
            if provided:
                assignments = ", ".join(f"{col} = ?" for col in provided)
                await conn.execute(
                    f"UPDATE webui_users SET {assignments} WHERE id = ?",
                    [*provided.values(), int(user_id)],
                )
            row = await self._fetchone(
                conn, "SELECT * FROM webui_users WHERE id = ?", (int(user_id),)
            )
        return _normalize_webui_user(row) if row is not None else None

    async def delete_webui_user(self, user_id: int) -> bool:
        async with self.transaction() as conn:
            cursor = await conn.execute("DELETE FROM webui_users WHERE id = ?", (int(user_id),))
            deleted = cursor.rowcount > 0
            await cursor.close()
        return deleted

    async def count_webui_users(self) -> int:
        async with self.read() as conn:
            cursor = await conn.execute("SELECT COUNT(*) FROM webui_users")
            row = await cursor.fetchone()
            await cursor.close()
        return int(row[0]) if row is not None else 0

    async def create_webui_session(
        self,
        id: str,
        user_id: int,
        created_at: str,
        last_seen_at: str,
        expires_at: str,
    ) -> None:
        async with self.transaction() as conn:
            await conn.execute(
                "INSERT INTO webui_sessions "
                "(id, user_id, created_at, last_seen_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (str(id), int(user_id), created_at, last_seen_at, expires_at),
            )

    async def get_webui_session(self, id: str) -> dict[str, Any] | None:
        async with self.read() as conn:
            return await self._fetchone(
                conn, "SELECT * FROM webui_sessions WHERE id = ?", (str(id),)
            )

    async def touch_webui_session(self, id: str, last_seen_at: str, expires_at: str) -> None:
        async with self.transaction() as conn:
            await conn.execute(
                "UPDATE webui_sessions SET last_seen_at = ?, expires_at = ? WHERE id = ?",
                (last_seen_at, expires_at, str(id)),
            )

    async def delete_webui_session(self, id: str) -> bool:
        async with self.transaction() as conn:
            cursor = await conn.execute("DELETE FROM webui_sessions WHERE id = ?", (str(id),))
            deleted = cursor.rowcount > 0
            await cursor.close()
        return deleted

    async def delete_webui_sessions_for_user(
        self, user_id: int, *, exclude_id: str | None = None
    ) -> int:
        async with self.transaction() as conn:
            if exclude_id is not None:
                cursor = await conn.execute(
                    "DELETE FROM webui_sessions WHERE user_id = ? AND id != ?",
                    (int(user_id), str(exclude_id)),
                )
            else:
                cursor = await conn.execute(
                    "DELETE FROM webui_sessions WHERE user_id = ?", (int(user_id),)
                )
            deleted = cursor.rowcount
            await cursor.close()
        return int(deleted)
