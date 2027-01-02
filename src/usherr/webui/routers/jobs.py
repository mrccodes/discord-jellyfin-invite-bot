"""Background job polling endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ...i18n import translate
from ..auth import (
    PERMISSION_SECURITY_MANAGE,
    PERMISSION_SETTINGS_READ,
    PERMISSION_SETTINGS_WRITE,
    PERMISSION_WEBHOOKS_READ,
    PERMISSION_WEBHOOKS_WRITE,
    has_permission,
    require_auth,
    require_csrf,
)
from ..jobs import JOB_KINDS
from ..schemas import JobCreateRequest
from . import get_runtime, request_locale

router = APIRouter(tags=["jobs"])


async def _require_job_reader(request: Request) -> dict[str, Any]:
    session = await require_auth(request)
    user = session["user"]
    if not (
        has_permission(user, PERMISSION_SETTINGS_READ)
        or has_permission(user, PERMISSION_WEBHOOKS_READ)
    ):
        raise HTTPException(
            status_code=403,
            detail=translate(
                "api.auth.insufficientPermissions",
                locale=request_locale(request),
                default="Insufficient permissions",
            ),
        )
    return session


_dep_jobs_read = Depends(_require_job_reader)


def _permission_for_job(kind: str) -> str:
    if kind == "apply_encryption":
        return PERMISSION_SECURITY_MANAGE
    if kind == "test_webhook":
        return PERMISSION_WEBHOOKS_WRITE
    return PERMISSION_SETTINGS_WRITE


@router.post("/jobs")
async def create_job(
    payload: JobCreateRequest,
    request: Request,
    _sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    session = await require_auth(request)
    locale = request_locale(request)
    runtime = get_runtime(request)
    if payload.kind not in JOB_KINDS:
        raise HTTPException(
            status_code=422,
            detail=translate(
                "api.jobs.unknownKind",
                locale=locale,
                default="unknown job kind: {{kind}}",
                kind=payload.kind,
            ),
        )
    required = _permission_for_job(payload.kind)
    if not has_permission(session["user"], required):
        raise HTTPException(
            status_code=403,
            detail=translate(
                "api.auth.insufficientPermissions",
                locale=locale,
                default="Insufficient permissions",
            ),
        )
    job_id = await runtime.jobs.submit(payload.kind, payload.target, locale=locale)
    return {"id": job_id}


@router.get("/jobs")
async def list_jobs(
    request: Request,
    _session: dict[str, Any] = _dep_jobs_read,
) -> list[dict[str, Any]]:
    runtime = get_runtime(request)
    return list(runtime.jobs.list_jobs())


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: str,
    request: Request,
    _session: dict[str, Any] = _dep_jobs_read,
) -> dict[str, Any]:
    runtime = get_runtime(request)
    job: dict[str, Any] | None = runtime.jobs.get(job_id)
    if job is None:
        raise HTTPException(
            status_code=404,
            detail=translate(
                "api.jobs.notFound",
                locale=request_locale(request),
                default="job not found",
            ),
        )
    return job
