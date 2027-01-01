from __future__ import annotations

import aiohttp
import pytest
from aioresponses import aioresponses

from usherr.clients.http import ApiError
from usherr.clients.questorr import QuestorrClient

BASE = "http://questorr.test"


def _login_mock(mocked: aioresponses, token: str = "token-1") -> None:
    mocked.post(
        f"{BASE}/api/auth/login",
        payload={"success": True},
        status=200,
        headers={"Set-Cookie": f"auth_token={token}; Path=/"},
    )


def _requests_for(mocked: aioresponses, method: str, url: str) -> list:
    for (req_method, req_url), calls in mocked.requests.items():
        if req_method == method and str(req_url) == url:
            return list(calls)
    return []


def _login_requests(mocked: aioresponses) -> list:
    return _requests_for(mocked, "POST", f"{BASE}/api/auth/login")


def _login_payload(mocked: aioresponses, index: int = 0) -> dict:
    return _login_requests(mocked)[index].kwargs["json"]


async def test_seerr_users_logs_in_and_sends_cookie(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked, "abc")
        mocked.get(
            f"{BASE}/api/seerr-users",
            payload={"success": True, "users": [{"id": 1, "username": "alice"}]},
            status=200,
        )
        users = await client.seerr_users()
    assert users == [{"id": 1, "username": "alice"}]
    assert _login_payload(mocked) == {
        "username": settings.questorr_username,
        "password": settings.questorr_password,
    }
    get_request = _requests_for(mocked, "GET", f"{BASE}/api/seerr-users")[0]
    assert get_request.kwargs["headers"] == {"Cookie": "auth_token=abc"}
    assert "json" not in get_request.kwargs


async def test_cookie_is_reused_across_requests(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked, "abc")
        mocked.get(f"{BASE}/api/seerr-users", payload={"success": True, "users": []}, status=200)
        mocked.get(f"{BASE}/api/seerr-users", payload={"success": True, "users": []}, status=200)
        await client.seerr_users()
        await client.seerr_users()
    assert len(_login_requests(mocked)) == 1
    assert len(_requests_for(mocked, "GET", f"{BASE}/api/seerr-users")) == 2


@pytest.mark.parametrize("status", [401, 403])
async def test_relogin_once_on_unauthorized(aiohttp_session, settings, status: int) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked, "first")
        mocked.get(f"{BASE}/api/seerr-users", body="expired", status=status)
        _login_mock(mocked, "second")
        mocked.get(
            f"{BASE}/api/seerr-users",
            payload={"success": True, "users": [{"id": 2}]},
            status=200,
        )
        assert await client.seerr_users() == [{"id": 2}]
    login_requests = _login_requests(mocked)
    assert len(login_requests) == 2
    get_requests = _requests_for(mocked, "GET", f"{BASE}/api/seerr-users")
    assert get_requests[0].kwargs["headers"] == {"Cookie": "auth_token=first"}
    assert get_requests[1].kwargs["headers"] == {"Cookie": "auth_token=second"}


async def test_still_unauthorized_after_relogin(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked, "first")
        mocked.get(f"{BASE}/api/seerr-users", body="nope", status=401)
        _login_mock(mocked, "second")
        mocked.get(f"{BASE}/api/seerr-users", body="still nope", status=401)
        with pytest.raises(ApiError) as exc_info:
            await client.seerr_users()
    assert exc_info.value.status == 401
    assert "HTTP 401" in str(exc_info.value)


async def test_get_http_error_without_relogin(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.get(f"{BASE}/api/seerr-users", body="boom", status=500)
        with pytest.raises(ApiError) as exc_info:
            await client.seerr_users()
    assert exc_info.value.status == 500
    assert len(_login_requests(mocked)) == 1


async def test_get_non_json_raises(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.get(f"{BASE}/api/seerr-users", body="not json", status=200)
        with pytest.raises(ApiError, match="non-JSON response"):
            await client.seerr_users()


async def test_get_network_error(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.get(
            f"{BASE}/api/seerr-users",
            exception=aiohttp.ClientConnectionError("refused"),
        )
        with pytest.raises(ApiError) as exc_info:
            await client.seerr_users()
    assert "ClientConnectionError" in str(exc_info.value)


async def test_seerr_users_unexpected_responses(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    for response in (
        {"success": False},
        {"success": True, "users": "bad"},
        ["list"],
        None,
    ):
        with aioresponses() as mocked:
            client._cookie = None
            _login_mock(mocked)
            mocked.get(f"{BASE}/api/seerr-users", payload=response, status=200)
            with pytest.raises(ApiError, match="seerr-users"):
                await client.seerr_users()


async def test_login_failures(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/api/auth/login", body="bad credentials", status=401)
        with pytest.raises(ApiError, match="Questorr login -> HTTP 401") as exc_info:
            await client.seerr_users()
    assert exc_info.value.status == 401

    with aioresponses() as mocked:
        mocked.post(f"{BASE}/api/auth/login", payload={"success": True}, status=200)
        with pytest.raises(ApiError, match="no auth_token cookie"):
            await client.seerr_users()
    assert client._cookie is None

    with aioresponses() as mocked:
        mocked.post(f"{BASE}/api/auth/login", exception=TimeoutError())
        with pytest.raises(ApiError, match="Questorr login"):
            await client.seerr_users()


async def test_upsert_mapping_success_and_relogin(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    mapping = {"discordUserId": "1", "seerrUserId": "2"}
    with aioresponses() as mocked:
        _login_mock(mocked, "first")
        mocked.post(f"{BASE}/api/user-mappings", body="expired", status=401)
        _login_mock(mocked, "second")
        mocked.post(f"{BASE}/api/user-mappings", payload={"success": True}, status=200)
        await client.upsert_mapping(mapping)
    post_requests = _requests_for(mocked, "POST", f"{BASE}/api/user-mappings")
    assert len(post_requests) == 2
    assert post_requests[0].kwargs["json"] == mapping
    assert post_requests[0].kwargs["headers"] == {"Cookie": "auth_token=first"}
    assert post_requests[1].kwargs["headers"] == {"Cookie": "auth_token=second"}


async def test_upsert_mapping_errors(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    mapping = {"discordUserId": "1", "seerrUserId": "2"}
    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.post(f"{BASE}/api/user-mappings", body="bad request", status=400)
        with pytest.raises(ApiError) as exc_info:
            await client.upsert_mapping(mapping)
    assert exc_info.value.status == 400

    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.post(f"{BASE}/api/user-mappings", payload={"success": False}, status=200)
        with pytest.raises(ApiError, match="rejected mapping"):
            await client.upsert_mapping(mapping)

    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.post(f"{BASE}/api/user-mappings", body="not json", status=200)
        with pytest.raises(ApiError, match="rejected mapping"):
            await client.upsert_mapping(mapping)

    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.post(f"{BASE}/api/user-mappings", body="", status=200)
        with pytest.raises(ApiError, match="rejected mapping"):
            await client.upsert_mapping(mapping)

    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.post(
            f"{BASE}/api/user-mappings",
            exception=aiohttp.ClientConnectionError("down"),
        )
        with pytest.raises(ApiError, match="ClientConnectionError"):
            await client.upsert_mapping(mapping)


async def test_delete_mapping_success_and_204(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.delete(f"{BASE}/api/user-mappings/123", payload={"success": True}, status=200)
        await client.delete_mapping("123")
    request = _requests_for(mocked, "DELETE", f"{BASE}/api/user-mappings/123")[0]
    assert request.kwargs["headers"] == {"Cookie": "auth_token=token-1"}
    assert "json" not in request.kwargs

    client2 = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.delete(f"{BASE}/api/user-mappings/123", status=204)
        await client2.delete_mapping("123")


async def test_delete_mapping_status_errors(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.delete(f"{BASE}/api/user-mappings/123", body="missing", status=404)
        with pytest.raises(ApiError) as exc_info:
            await client.delete_mapping("123")
    assert exc_info.value.status == 404

    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.delete(f"{BASE}/api/user-mappings/123", body="boom", status=500)
        with pytest.raises(ApiError) as exc_info:
            await client.delete_mapping("123")
    assert exc_info.value.status == 500

    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.delete(f"{BASE}/api/user-mappings/123", payload={"success": False}, status=200)
        with pytest.raises(ApiError, match="rejected mapping deletion"):
            await client.delete_mapping("123")

    with aioresponses() as mocked:
        _login_mock(mocked)
        mocked.delete(f"{BASE}/api/user-mappings/123", body="not json", status=200)
        await client.delete_mapping("123")


async def test_delete_mapping_relogin_once(aiohttp_session, settings) -> None:
    client = QuestorrClient(aiohttp_session, settings)
    with aioresponses() as mocked:
        _login_mock(mocked, "first")
        mocked.delete(f"{BASE}/api/user-mappings/123", body="expired", status=403)
        _login_mock(mocked, "second")
        mocked.delete(f"{BASE}/api/user-mappings/123", payload={"success": True}, status=200)
        await client.delete_mapping("123")
    deletes = _requests_for(mocked, "DELETE", f"{BASE}/api/user-mappings/123")
    assert len(deletes) == 2
    assert deletes[1].kwargs["headers"] == {"Cookie": "auth_token=second"}
