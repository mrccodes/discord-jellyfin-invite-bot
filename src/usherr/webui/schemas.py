"""Pydantic request/response models for the Web UI API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PasscodeRequest(BaseModel):
    passcode: str = ""


class SetupDraftRequest(BaseModel):
    step: int = 1
    values: dict[str, Any] = Field(default_factory=dict)


class SettingUpdateRequest(BaseModel):
    value: Any = None


class BulkSettingsRequest(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


class WebhookPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = ""
    enabled: bool = True
    url: str = ""
    method: str = "POST"
    events: list[str] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    secret: str | None = None
    timeout_seconds: int = 20
    retries: int = 5
    gate: bool = False
    gate_failure: str = "block"
    payload: Any = None


class JobCreateRequest(BaseModel):
    kind: str
    target: Any = None


class SessionResponse(BaseModel):
    authenticated: bool
    csrf_token: str
    setup_complete: bool
    expires_at: str


class JobResponse(BaseModel):
    id: str
    kind: str
    status: str
    progress: int
    result: Any = None
    error: str | None = None


class DocIndexItem(BaseModel):
    slug: str
    title: str
    section: str


class DocContent(BaseModel):
    title: str
    markdown: str


__all__ = [
    "BulkSettingsRequest",
    "DocContent",
    "DocIndexItem",
    "JobCreateRequest",
    "JobResponse",
    "PasscodeRequest",
    "SessionResponse",
    "SettingUpdateRequest",
    "SetupDraftRequest",
    "WebhookPayload",
]
