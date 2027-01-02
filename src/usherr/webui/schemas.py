"""Pydantic request/response models for the Web UI API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class BootstrapRequest(BaseModel):
    username: str = ""
    password: str = ""


class LoginRequest(BaseModel):
    username: str = ""
    password: str = ""


class PasswordChangeRequest(BaseModel):
    current_password: str = ""
    new_password: str = ""


class UserCreateRequest(BaseModel):
    username: str = ""
    password: str = ""
    permissions: list[str] = Field(default_factory=list)
    preset: str | None = None


class UserUpdateRequest(BaseModel):
    permissions: list[str] | None = None
    disabled: bool | None = None
    password: str | None = None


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
    bootstrapped: bool
    csrf_token: str
    setup_complete: bool
    user: dict[str, Any] | None = None
    expires_at: str | None = None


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
    lang: str
    base: str


class DocContent(BaseModel):
    title: str
    markdown: str


__all__ = [
    "BootstrapRequest",
    "BulkSettingsRequest",
    "DocContent",
    "DocIndexItem",
    "JobCreateRequest",
    "JobResponse",
    "LoginRequest",
    "PasswordChangeRequest",
    "SessionResponse",
    "SettingUpdateRequest",
    "SetupDraftRequest",
    "UserCreateRequest",
    "UserUpdateRequest",
    "WebhookPayload",
]
