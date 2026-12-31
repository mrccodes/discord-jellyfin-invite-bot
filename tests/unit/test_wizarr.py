from __future__ import annotations

from types import SimpleNamespace

import pytest
from aioresponses import aioresponses

from usherr.clients.http import ApiError
from usherr.clients.wizarr import WizarrClient
from usherr.models import TargetUser

BASE = "http://wizarr.test"


def _headers(settings) -> dict:
    return {"X-API-Key": settings.wizarr_api_key}


async def test_create_invitation_with_target_user(aiohttp_session, make_settings) -> None:
    settings = make_settings(
        wizarr_server_ids=(1, 2),
        wizarr_library_ids=(10, 20),
        wizarr_expires_days=7,
        wizarr_duration="30",
        wizarr_allow_downloads=True,
        wizarr_allow_live_tv=True,
    )
    client = WizarrClient(aiohttp_session, settings)
    target = TargetUser(
        discord_id="123",
        username="alice",
        display_name="Alice Display",
        roles=(1,),
    )
    with aioresponses() as mocked:
        mocked.post(
            f"{BASE}/api/invitations",
            payload={"invitation": {"id": 5, "code": "abc"}},
            status=200,
        )
        inv = await client.create_invitation(target)
    assert inv == {"id": 5, "code": "abc"}
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["headers"] == _headers(settings)
    payload = request.kwargs["json"]
    assert payload == {
        "server_ids": [1, 2],
        "expires_in_days": 7,
        "duration": "30",
        "unlimited": False,
        "label": "discord:123 (alice)",
        "guest_name": "Alice Display",
        "allow_downloads": True,
        "allow_live_tv": True,
        "library_ids": [10, 20],
    }


async def test_create_invitation_with_discord_like_object_and_overrides(
    aiohttp_session, make_settings
) -> None:
    settings = make_settings(wizarr_library_ids=(), wizarr_expires_days=None)
    client = WizarrClient(aiohttp_session, settings)
    target = SimpleNamespace(id=456, name="bob", display_name="Bob")
    long_label = "l" * 150
    with aioresponses() as mocked:
        mocked.post(
            f"{BASE}/api/invitations",
            payload={"id": 9, "url": "https://join.test/j/xyz"},
            status=200,
        )
        inv = await client.create_invitation(
            target, expires_in_days=30, duration="unlimited", label=long_label
        )
    assert inv == {"id": 9, "url": "https://join.test/j/xyz"}
    payload = list(mocked.requests.values())[0][0].kwargs["json"]
    assert payload["expires_in_days"] == 30
    assert payload["duration"] == "unlimited"
    assert payload["label"] == "l" * 100
    assert payload["guest_name"] == "Bob"
    assert "library_ids" not in payload


async def test_create_invitation_null_settings_expiry(aiohttp_session, make_settings) -> None:
    settings = make_settings(wizarr_expires_days=None)
    client = WizarrClient(aiohttp_session, settings)
    target = SimpleNamespace(id=1, name="carol", display_name="")
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/api/invitations", payload={"code": "c"}, status=200)
        await client.create_invitation(target)
    payload = list(mocked.requests.values())[0][0].kwargs["json"]
    assert payload["expires_in_days"] is None
    assert payload["guest_name"] == "carol"


@pytest.mark.parametrize(
    "response",
    [
        {"status": "ok"},
        {"invitation": {"id": 1}},
        ["not", "a", "dict"],
    ],
)
async def test_create_invitation_unexpected_response(aiohttp_session, settings, response) -> None:
    client = WizarrClient(aiohttp_session, settings)
    target = SimpleNamespace(id=1, name="alice", display_name="Alice")
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/api/invitations", payload=response, status=200)
        with pytest.raises(ApiError, match="unexpected Wizarr create response"):
            await client.create_invitation(target)


async def test_create_invitation_http_error(aiohttp_session, settings) -> None:
    client = WizarrClient(aiohttp_session, settings)
    target = SimpleNamespace(id=1, name="alice", display_name="Alice")
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/api/invitations", body="nope", status=500)
        with pytest.raises(ApiError) as exc_info:
            await client.create_invitation(target)
    assert exc_info.value.status == 500


async def test_list_invitations_variants(aiohttp_session, settings) -> None:
    client = WizarrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.get(
            f"{BASE}/api/invitations",
            payload={"invitations": [{"id": 1}, {"id": 2}]},
            status=200,
        )
        assert await client.list_invitations() == [{"id": 1}, {"id": 2}]
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/api/invitations", payload=[{"id": 3}], status=200)
        assert await client.list_invitations() == [{"id": 3}]
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/api/invitations", payload={"invitations": None}, status=200)
        assert await client.list_invitations() == []
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/api/invitations", body="", status=200)
        assert await client.list_invitations() == []
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/api/invitations", body="bad", status=502)
        with pytest.raises(ApiError) as exc_info:
            await client.list_invitations()
    assert exc_info.value.status == 502


async def test_delete_invitation(aiohttp_session, settings) -> None:
    client = WizarrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/api/invitations/55", status=200)
        await client.delete_invitation(55)
    assert len(mocked.requests) == 1
    # None is a no-op and issues no request.
    with aioresponses() as mocked:
        await client.delete_invitation(None)
    assert mocked.requests == {}
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/api/invitations/55", status=404)
        with pytest.raises(ApiError) as exc_info:
            await client.delete_invitation(55)
    assert exc_info.value.status == 404


async def test_delete_user(aiohttp_session, settings) -> None:
    client = WizarrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/api/users/12", status=204)
        await client.delete_user(12)
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["headers"] == _headers(settings)
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/api/users/12", body="missing", status=404)
        with pytest.raises(ApiError) as exc_info:
            await client.delete_user(12)
    assert exc_info.value.status == 404


async def test_update_user_expiry(aiohttp_session, settings) -> None:
    client = WizarrClient(aiohttp_session, settings)
    expires = "2026-02-01T12:00:00+00:00"
    with aioresponses() as mocked:
        mocked.put(f"{BASE}/api/users/12/update-expiry", payload={"success": True}, status=200)
        await client.update_user_expiry(12, expires)
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["json"] == {"expires": expires}
    assert request.kwargs["headers"] == _headers(settings)
    with aioresponses() as mocked:
        mocked.put(f"{BASE}/api/users/12/update-expiry", body="forbidden", status=403)
        with pytest.raises(ApiError) as exc_info:
            await client.update_user_expiry(12, expires)
    assert exc_info.value.status == 403


async def test_update_user_expiry_timeout(aiohttp_session, settings) -> None:
    client = WizarrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.put(
            f"{BASE}/api/users/12/update-expiry",
            exception=TimeoutError(),
        )
        with pytest.raises(ApiError) as exc_info:
            await client.update_user_expiry(12, "2026-02-01T12:00:00+00:00")
    assert exc_info.value.status is None


def test_full_invite_url(make_settings) -> None:
    settings = make_settings(wizarr_public_url="https://join.example.test")
    client = WizarrClient(None, settings)  # type: ignore[arg-type]
    assert client.full_invite_url({"url": "https://other.test/j/x"}) == "https://other.test/j/x"
    assert client.full_invite_url({"url": "/j/abc"}) == "https://join.example.test/j/abc"
    assert client.full_invite_url({"url": "j/abc"}) == "https://join.example.test/j/abc"
    assert client.full_invite_url({"code": "cde"}) == "https://join.example.test/j/cde"
    assert (
        client.full_invite_url({"url": "/j/x", "code": "ignored"})
        == "https://join.example.test/j/x"
    )
    with pytest.raises(ApiError, match="neither url nor code"):
        client.full_invite_url({"id": 1})


async def test_resolve_used_by_plain_username_no_request(aiohttp_session, settings) -> None:
    client = WizarrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        assert await client.resolve_used_by("alice") == "alice"
        assert await client.resolve_used_by("  alice  ") == "alice"
        assert await client.resolve_used_by("") == ""
    assert mocked.requests == {}


async def test_resolve_used_by_object_reference(aiohttp_session, settings) -> None:
    client = WizarrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.get(
            f"{BASE}/api/users",
            payload={"users": [{"id": 5, "username": "other"}, {"id": 6, "username": "wizuser"}]},
            status=200,
        )
        assert await client.resolve_used_by("<User 6>") == "wizuser"
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["headers"] == _headers(settings)
    with aioresponses() as mocked:
        mocked.get(
            f"{BASE}/api/users",
            payload=[{"id": "7", "username": "listuser"}],
            status=200,
        )
        assert await client.resolve_used_by("<User 7>") == "listuser"


async def test_resolve_used_by_missing_user_raises(aiohttp_session, settings) -> None:
    client = WizarrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/api/users", payload={"users": [{"id": 1}]}, status=200)
        with pytest.raises(ApiError, match="no such user"):
            await client.resolve_used_by("<User 6>")
