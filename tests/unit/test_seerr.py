from __future__ import annotations

import pytest
from aioresponses import aioresponses

from usherr.clients.http import ApiError
from usherr.clients.seerr import SeerrClient, match_seerr_users

BASE = "http://seerr.test/api/v1"


def _headers(settings) -> dict:
    return {"X-Api-Key": settings.seerr_api_key}


async def test_ensure_user_created_from_dict_response(aiohttp_session, settings) -> None:
    client = SeerrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.post(
            f"{BASE}/user/import-from-jellyfin",
            payload={"createdUsers": [{"id": 7, "username": "alice"}]},
            status=200,
        )
        user = await client.ensure_user("jf-1", "alice")
    assert user == {"id": 7, "username": "alice"}
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["headers"] == _headers(settings)
    assert request.kwargs["json"] == {"jellyfinUserIds": ["jf-1"]}


async def test_ensure_user_created_from_list_response(aiohttp_session, settings) -> None:
    client = SeerrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.post(
            f"{BASE}/user/import-from-jellyfin",
            payload=[{"id": 8, "username": "bob"}],
            status=200,
        )
        user = await client.ensure_user("jf-2", "bob")
    assert user == {"id": 8, "username": "bob"}


async def test_ensure_user_falls_back_to_listing_by_jellyfin_id(aiohttp_session, settings) -> None:
    client = SeerrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.post(
            f"{BASE}/user/import-from-jellyfin",
            payload={"createdUsers": []},
            status=200,
        )
        mocked.get(
            f"{BASE}/user?take=1000",
            payload={
                "results": [
                    {"id": 1, "username": "other", "jellyfinUserId": "jf-other"},
                    {"id": 2, "username": "alice", "jellyfinUserId": "jf-1"},
                ]
            },
            status=200,
        )
        user = await client.ensure_user("jf-1", "alice")
    assert user == {"id": 2, "username": "alice", "jellyfinUserId": "jf-1"}
    get_request = list(mocked.requests.values())[1][0]
    assert get_request.kwargs["headers"] == _headers(settings)


async def test_ensure_user_falls_back_to_listing_by_username_and_display_name(
    aiohttp_session, settings
) -> None:
    client = SeerrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/user/import-from-jellyfin", payload={}, status=200)
        mocked.get(
            f"{BASE}/user?take=1000",
            payload=[{"id": 3, "username": "alice"}],
            status=200,
        )
        assert await client.ensure_user("jf-1", "ALICE") == {"id": 3, "username": "alice"}
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/user/import-from-jellyfin", payload={"createdUsers": None}, status=200)
        mocked.get(
            f"{BASE}/user?take=1000",
            payload={"results": [{"id": 4, "username": "x", "displayName": "Alice Display"}]},
            status=200,
        )
        assert await client.ensure_user("jf-1", "alice display") == {
            "id": 4,
            "username": "x",
            "displayName": "Alice Display",
        }


async def test_ensure_user_no_match_returns_none(aiohttp_session, settings) -> None:
    client = SeerrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/user/import-from-jellyfin", payload={"createdUsers": []}, status=200)
        mocked.get(
            f"{BASE}/user?take=1000",
            payload={"results": [{"id": 1, "username": "someone"}]},
            status=200,
        )
        assert await client.ensure_user("jf-1", "alice") is None
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/user/import-from-jellyfin", payload={"createdUsers": []}, status=200)
        mocked.get(f"{BASE}/user?take=1000", payload=None, status=200)
        assert await client.ensure_user("jf-1", "alice") is None


async def test_ensure_user_created_entry_not_dict_returns_none(aiohttp_session, settings) -> None:
    client = SeerrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/user/import-from-jellyfin", payload=["bad"], status=200)
        assert await client.ensure_user("jf-1", "alice") is None


async def test_find_user(aiohttp_session, settings) -> None:
    client = SeerrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/user/7", payload={"id": 7, "username": "alice"}, status=200)
        assert await client.find_user(7) == {"id": 7, "username": "alice"}
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/user/7", body="not found", status=404)
        assert await client.find_user(7) is None
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/user/7", body="boom", status=500)
        with pytest.raises(ApiError) as exc_info:
            await client.find_user(7)
    assert exc_info.value.status == 500
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/user/7", payload="text", status=200)
        with pytest.raises(ApiError, match="unexpected Seerr GET"):
            await client.find_user(7)


async def test_delete_user(aiohttp_session, settings) -> None:
    client = SeerrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/user/7", status=204)
        await client.delete_user(7)
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["headers"] == _headers(settings)
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/user/7", body="gone", status=404)
        with pytest.raises(ApiError) as exc_info:
            await client.delete_user(7)
    assert exc_info.value.status == 404
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/user/7", body="forbidden", status=403)
        with pytest.raises(ApiError) as exc_info:
            await client.delete_user(7)
    assert exc_info.value.status == 403


def test_match_seerr_users() -> None:
    users = [
        {"id": 1, "username": "alice", "displayName": "Alice", "email": "alice@example.test"},
        {"id": 2, "username": "bob", "displayName": "Bob", "email": "bob@example.test"},
        {"id": 3, "username": "alice", "displayName": "Alice Two"},
    ]
    assert match_seerr_users(users, "") == []
    assert match_seerr_users(users, "   ") == []
    assert match_seerr_users(users, "2") == [users[1]]
    assert match_seerr_users(users, " 2 ") == [users[1]]
    assert match_seerr_users(users, "ALICE") == [users[0], users[2]]
    assert match_seerr_users(users, "alice@example.test") == [users[0]]
    assert match_seerr_users(users, "bob's display") == []
    assert match_seerr_users(users, "BOB") == [users[1]]
    assert match_seerr_users(users, "missing") == []
    assert match_seerr_users([], "anything") == []
