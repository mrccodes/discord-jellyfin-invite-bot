from __future__ import annotations

import pytest
from aioresponses import aioresponses

from usherr.clients.http import ApiError
from usherr.clients.jellyfin import JellyfinClient

BASE = "http://jellyfin.test"


def _headers(settings) -> dict:
    return {"Authorization": f'MediaBrowser Token="{settings.jellyfin_api_key}"'}


async def test_find_user_case_insensitive(aiohttp_session, settings) -> None:
    client = JellyfinClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.get(
            f"{BASE}/Users",
            payload=[
                {"Id": "1", "Name": "Other"},
                {"Id": "2", "Name": "Alice"},
            ],
            status=200,
        )
        user = await client.find_user("aLiCe")
    assert user == {"Id": "2", "Name": "Alice"}
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["headers"] == _headers(settings)


async def test_find_user_missing_returns_none(aiohttp_session, settings) -> None:
    client = JellyfinClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/Users", payload=[{"Id": "1", "Name": "Other"}], status=200)
        assert await client.find_user("alice") is None


async def test_find_user_unexpected_shape(aiohttp_session, settings) -> None:
    client = JellyfinClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/Users", payload={"Users": []}, status=200)
        with pytest.raises(ApiError, match="unexpected Jellyfin /Users response"):
            await client.find_user("alice")
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/Users", payload=[{"Id": "1", "Name": None}], status=200)
        assert await client.find_user("alice") is None


async def test_get_user(aiohttp_session, settings) -> None:
    client = JellyfinClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.get(
            f"{BASE}/Users/u1",
            payload={"Id": "u1", "Name": "alice", "Policy": {"IsDisabled": False}},
            status=200,
        )
        user = await client.get_user("u1")
    assert user["Name"] == "alice"
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/Users/u1", payload="not-a-dict", status=200)
        with pytest.raises(ApiError, match="unexpected Jellyfin GET"):
            await client.get_user("u1")
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/Users/u1", body="missing", status=404)
        with pytest.raises(ApiError) as exc_info:
            await client.get_user("u1")
    assert exc_info.value.status == 404


async def test_delete_user(aiohttp_session, settings) -> None:
    client = JellyfinClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/Users/u1", status=204)
        await client.delete_user("u1")
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["headers"] == _headers(settings)
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/Users/u1", body="gone", status=404)
        with pytest.raises(ApiError) as exc_info:
            await client.delete_user("u1")
    assert exc_info.value.status == 404
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/Users/u1", body="forbidden", status=403)
        with pytest.raises(ApiError) as exc_info:
            await client.delete_user("u1")
    assert exc_info.value.status == 403


async def test_get_policy(aiohttp_session, settings) -> None:
    client = JellyfinClient(aiohttp_session, settings)
    policy = {"IsDisabled": False, "IsAdministrator": False}
    with aioresponses() as mocked:
        mocked.get(
            f"{BASE}/Users/u1",
            payload={"Id": "u1", "Policy": policy},
            status=200,
        )
        assert await client.get_policy("u1") == policy
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/Users/u1", payload={"Id": "u1"}, status=200)
        with pytest.raises(ApiError, match="has no Policy"):
            await client.get_policy("u1")
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/Users/u1", payload={"Id": "u1", "Policy": "bad"}, status=200)
        with pytest.raises(ApiError, match="has no Policy"):
            await client.get_policy("u1")


async def test_update_policy_posts_full_policy(aiohttp_session, settings) -> None:
    client = JellyfinClient(aiohttp_session, settings)
    policy = {"IsDisabled": True, "IsAdministrator": False, "EnabledFolders": ["a"]}
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/Users/u1/Policy", status=204)
        await client.update_policy("u1", policy)
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["headers"] == _headers(settings)
    assert request.kwargs["json"] == policy
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/Users/u1/Policy", body="cannot disable admin", status=403)
        with pytest.raises(ApiError) as exc_info:
            await client.update_policy("u1", policy)
    assert exc_info.value.status == 403
