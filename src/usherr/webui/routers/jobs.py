"""Background job polling endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import require_auth, require_csrf
from ..jobs import JOB_KINDS
from ..schemas import JobCreateRequest
from . import get_runtime

router = APIRouter(tags=["jobs"])


@router.post("/jobs")
async def create_job(
    payload: JobCreateRequest,
    request: Request,
    _sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    runtime = get_runtime(request)
    if payload.kind not in JOB_KINDS:
        raise HTTPException(status_code=422, detail=f"unknown job kind: {payload.kind}")
    job_id = await runtime.jobs.submit(payload.kind, payload.target)
    return {"id": job_id}


@router.get("/jobs")
async def list_jobs(
    request: Request,
    _sid: str = Depends(require_auth),
) -> list[dict[str, Any]]:
    runtime = get_runtime(request)
    return list(runtime.jobs.list_jobs())


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: str,
    request: Request,
    _sid: str = Depends(require_auth),
) -> dict[str, Any]:
    runtime = get_runtime(request)
    job: dict[str, Any] | None = runtime.jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job
