"""In-process background job runner for connection tests and admin actions."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from uuid import uuid4

import aiohttp

from ..clients.http import ApiError, http_json
from ..clients.questorr import QuestorrClient
from ..clients.wizarr import WizarrClient
from ..config import Settings

log = logging.getLogger("usherr.webui.jobs")

JOB_KINDS: frozenset[str] = frozenset(
    {
        "test_discord",
        "test_wizarr",
        "discover_wizarr_servers",
        "test_jellyfin",
        "test_seerr",
        "test_questorr",
        "test_webhook",
        "apply_encryption",
    }
)

DEFAULT_JOB_TIMEOUT = 120.0
_DISCORD_ME_URL = "https://discord.com/api/v10/users/@me"


def _normalize_id_name(items: Any, kind: str) -> list[dict[str, Any]]:
    if isinstance(items, dict):
        for key in (kind, "items", "results", "data"):
            value = items.get(key)
            if isinstance(value, list):
                items = value
                break
        else:
            items = []
    if not isinstance(items, list):
        return []
    singular = "server" if kind == "servers" else "library"
    out: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            raw_id = item.get("id")
            if raw_id is None:
                raw_id = item.get(f"{singular}_id")
            if raw_id is None:
                raw_id = item.get("value")
            name = item.get("name") or item.get("title") or raw_id
            out.append({"id": raw_id, "name": str(name) if name is not None else ""})
        else:
            out.append({"id": item, "name": str(item)})
    return out


class JobManager:
    """Runs short-lived background jobs and tracks their status."""

    def __init__(self, runtime: Any, *, timeout: float = DEFAULT_JOB_TIMEOUT) -> None:
        self.runtime = runtime
        self.timeout = float(timeout)
        self._jobs: dict[str, dict[str, Any]] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    async def submit(self, kind: str, target: Any = None) -> str:
        if kind not in JOB_KINDS:
            raise ValueError(f"unknown job kind: {kind}")
        job_id = f"job_{uuid4().hex}"
        self._jobs[job_id] = {
            "id": job_id,
            "kind": kind,
            "target": target,
            "status": "queued",
            "progress": 0,
            "result": None,
            "error": None,
        }
        task = asyncio.create_task(self._run(job_id, kind, target), name=f"usherr-job-{kind}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job_id

    def get(self, job_id: str) -> dict[str, Any] | None:
        record = self._jobs.get(job_id)
        return self._snapshot(record) if record is not None else None

    def list_jobs(self) -> list[dict[str, Any]]:
        return [self._snapshot(record) for record in self._jobs.values()]

    @staticmethod
    def _snapshot(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": record["id"],
            "kind": record["kind"],
            "status": record["status"],
            "progress": record["progress"],
            "result": record["result"],
            "error": record["error"],
        }

    async def shutdown(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    async def _run(self, job_id: str, kind: str, target: Any) -> None:
        record = self._jobs[job_id]
        record["status"] = "running"
        record["progress"] = 5
        try:
            result = await asyncio.wait_for(self._execute(kind, target), timeout=self.timeout)
        except TimeoutError:
            error = f"job timed out after {self.timeout:g}s"
            record["status"] = "failed"
            record["error"] = error
            record["result"] = {"ok": False, "error": error}
            log.warning("job %s (%s) timed out", job_id, kind)
            return
        except asyncio.CancelledError:
            record["status"] = "failed"
            record["error"] = "job cancelled"
            raise
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            record["status"] = "failed"
            record["error"] = error
            record["result"] = {"ok": False, "error": error}
            log.warning("job %s (%s) failed: %s", job_id, kind, error)
            return

        record["result"] = result
        record["progress"] = 100
        if isinstance(result, dict) and result.get("ok") is False:
            message = result.get("error") or result.get("detail") or "job failed"
            record["status"] = "failed"
            record["error"] = str(message)
        else:
            record["status"] = "done"
            record["error"] = None

    async def _settings(self) -> Settings:
        config_store = getattr(self.runtime, "config_store", None)
        if config_store is not None:
            try:
                result: Settings = await config_store.get_settings()
                return result
            except Exception:
                log.exception("could not refresh settings for job; using runtime snapshot")
        settings: Settings = self.runtime.settings
        return settings

    def _session(self) -> aiohttp.ClientSession:
        session: aiohttp.ClientSession = self.runtime.session
        return session

    async def _execute(self, kind: str, target: Any) -> dict[str, Any]:
        if kind == "test_discord":
            return await self._test_discord()
        if kind == "test_wizarr":
            return await self._test_wizarr()
        if kind == "discover_wizarr_servers":
            return await self._discover_wizarr()
        if kind == "test_jellyfin":
            return await self._test_jellyfin()
        if kind == "test_seerr":
            return await self._test_seerr()
        if kind == "test_questorr":
            return await self._test_questorr()
        if kind == "test_webhook":
            return await self._test_webhook(target)
        if kind == "apply_encryption":
            return await self._apply_encryption()
        raise ValueError(f"unknown job kind: {kind}")

    async def _test_discord(self) -> dict[str, Any]:
        settings = await self._settings()
        token = settings.discord_token
        if not token:
            return {"ok": False, "error": "Discord token is not configured"}
        session = self._session()
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        try:
            async with session.get(
                _DISCORD_ME_URL,
                headers={"Authorization": f"Bot {token}"},
                timeout=timeout,
            ) as response:
                status = response.status
                text = await response.text()
                if status != 200:
                    return {
                        "ok": False,
                        "error": f"Discord API HTTP {status}: {' '.join(text[:200].split())}",
                    }
                data = json.loads(text)
        except (TimeoutError, aiohttp.ClientError) as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        except ValueError:
            return {"ok": False, "error": "Discord API returned invalid JSON"}
        if not isinstance(data, dict):
            return {"ok": False, "error": "unexpected Discord API response"}
        return {
            "ok": True,
            "username": data.get("username"),
            "bot_id": data.get("id"),
        }

    async def _test_wizarr(self) -> dict[str, Any]:
        settings = await self._settings()
        client = WizarrClient(self._session(), settings)
        invitations = await client.list_invitations()
        return {"ok": True, "invitation_count": len(invitations)}

    async def _discover_wizarr(self) -> dict[str, Any]:
        settings = await self._settings()
        base = (settings.wizarr_url or "").strip()
        api_key = (settings.wizarr_api_key or "").strip()
        if not base or not api_key:
            return {
                "ok": False,
                "error": "Wizarr URL and API key must be configured and tested first.",
            }
        session = self._session()
        headers = {"X-API-Key": api_key}
        try:
            servers_data = await http_json(session, "GET", f"{base}/api/servers", headers=headers)
            libraries_data = await http_json(
                session, "GET", f"{base}/api/libraries", headers=headers
            )
        except ApiError as exc:
            return {"ok": False, "error": f"Wizarr discovery failed: {exc}"}
        except Exception as exc:
            return {"ok": False, "error": f"Wizarr discovery failed: {exc}"}
        return {
            "ok": True,
            "servers": _normalize_id_name(servers_data, "servers"),
            "libraries": _normalize_id_name(libraries_data, "libraries"),
        }

    async def _test_jellyfin(self) -> dict[str, Any]:
        settings = await self._settings()
        session = self._session()
        headers = {"Authorization": f'MediaBrowser Token="{settings.jellyfin_api_key}"'}
        users = await http_json(session, "GET", f"{settings.jellyfin_url}/Users", headers=headers)
        if not isinstance(users, list):
            raise ApiError(f"unexpected Jellyfin /Users response: {str(users)[:200]}")
        return {"ok": True, "user_count": len(users)}

    async def _test_seerr(self) -> dict[str, Any]:
        settings = await self._settings()
        session = self._session()
        headers = {"X-Api-Key": settings.seerr_api_key}
        await http_json(session, "GET", f"{settings.seerr_api_url}/user?take=1", headers=headers)
        return {"ok": True}

    async def _test_questorr(self) -> dict[str, Any]:
        settings = await self._settings()
        client = QuestorrClient(self._session(), settings)
        users = await client.seerr_users()
        return {"ok": True, "user_count": len(users)}

    async def _resolve_hook_name(self, target: Any) -> str:
        if target is None:
            raise ValueError("webhook target is required")
        if isinstance(target, str) and not target.strip().isdigit():
            return target.strip()
        raw = str(target).strip()
        repo = getattr(self.runtime, "repo", None)
        if repo is not None:
            row = None
            if raw.isdigit():
                row = await repo.get_webhook(int(raw))
            if row is None:
                row = await repo.get_webhook_by_name(raw)
            if row is not None:
                return str(row["name"])
        return raw

    async def _test_webhook(self, target: Any) -> dict[str, Any]:
        name = await self._resolve_hook_name(target)
        webhooks = self.runtime.webhooks
        if webhooks is None:
            return {"ok": False, "detail": "webhook service is not available"}
        ok, detail = await webhooks.send_test_event(name)
        return {"ok": bool(ok), "detail": detail}

    async def _apply_encryption(self) -> dict[str, Any]:
        config_store = self.runtime.config_store
        if config_store is None:
            return {"ok": False, "error": "configuration store is not available"}
        count = await config_store.enable_encryption()
        return {"ok": True, "encrypted_count": count}


__all__ = ["JOB_KINDS", "JobManager"]
