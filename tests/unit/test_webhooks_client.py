from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

import aiohttp
import pytest
from aioresponses import aioresponses

from usherr.clients.http import ApiError
from usherr.clients.webhooks import (
    EVENT_TYPES,
    MAX_RESPONSE_TEXT,
    DeliveryResponse,
    HookSpec,
    WebhookDeliveryClient,
    expand_env_vars,
    hooks_from_rows,
    hooks_from_rows_with_errors,
    parse_relay,
    render_payload,
    seal_header_value,
    sign_body,
    unseal_header_value,
)
from usherr.secrets import SecretStore

TEST_KEY = "A" * 32


def _row(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "id": 1,
        "name": "test-hook",
        "enabled": 1,
        "url": "https://hooks.test/endpoint",
        "method": "POST",
        "events": '["onboarding.requested"]',
        "headers": "{}",
        "secret": None,
        "timeout_seconds": 20,
        "retries": 5,
        "gate": 0,
        "gate_failure": "block",
        "payload": None,
    }
    values.update(overrides)
    return values


def _hook(**overrides: Any) -> HookSpec:
    values: dict[str, Any] = {
        "name": "test-hook",
        "url": "https://hooks.test/endpoint",
        "events": frozenset({"onboarding.requested"}),
    }
    values.update(overrides)
    return HookSpec(**values)


def test_event_types_and_exports() -> None:
    assert "onboarding.requested" in EVENT_TYPES
    assert "user.guestpass.expired" in EVENT_TYPES
    assert "member.role_lost" in EVENT_TYPES
    assert len(EVENT_TYPES) == 14
    assert issubclass(ApiError, RuntimeError)


def test_expand_env_vars_resolves_and_lists_missing_without_values() -> None:
    assert expand_env_vars("${A}/x/${B}", {"A": "https://a", "B": "b"}) == "https://a/x/b"
    assert expand_env_vars("no vars") == "no vars"
    with pytest.raises(ValueError) as exc_info:
        expand_env_vars(
            "${MISSING_ONE}/${MISSING_ONE}/${MISSING_TWO}",
            {"UNUSED_SECRET": "do-not-leak-value"},
        )
    message = str(exc_info.value)
    assert "MISSING_ONE" in message
    assert "MISSING_TWO" in message
    assert "do-not-leak-value" not in message


def test_expand_env_vars_defaults_to_os_environ(monkeypatch) -> None:
    monkeypatch.setenv("USHER_TEST_WEBHOOK_BASE", "https://env.test")
    assert expand_env_vars("${USHER_TEST_WEBHOOK_BASE}/hook") == "https://env.test/hook"


def test_hooks_from_rows_valid_row_with_env_expansion_and_defaults() -> None:
    rows = [
        _row(
            id=1,
            name="vpn-onboard",
            url="${N8N_BASE}/webhook/usherr-onboard",
            events='["onboarding.requested"]',
            method="post",
            headers=json.dumps(
                {
                    "Authorization": "Bearer ${VPN_TOKEN}",
                    "X-Static": "yes",
                }
            ),
            secret="${VPN_SECRET}",
            timeout_seconds=15,
            retries=2,
            gate=1,
            gate_failure="continue",
            payload=json.dumps(
                {
                    "event": "${event.type}",
                    "discord_id": "${data.discord.id}",
                }
            ),
        ),
        _row(
            id=2,
            name="audit",
            url="https://hooks.test/audit",
            events='"*"',
        ),
    ]
    hooks = hooks_from_rows(rows)
    assert len(hooks) == 2
    first = hooks[0]
    assert first.name == "vpn-onboard"
    assert first.url == "${N8N_BASE}/webhook/usherr-onboard"
    assert first.events == frozenset({"onboarding.requested"})
    assert first.method == "POST"
    assert first.headers == {
        "Authorization": "Bearer ${VPN_TOKEN}",
        "X-Static": "yes",
    }
    assert first.secret == "${VPN_SECRET}"
    assert first.timeout_seconds == 15
    assert first.retries == 2
    assert first.gate is True
    assert first.gate_failure == "continue"
    # payload is not env-expanded; it stays an event template.
    assert first.payload == {
        "event": "${event.type}",
        "discord_id": "${data.discord.id}",
    }
    second = hooks[1]
    assert second.name == "audit"
    assert second.url == "https://hooks.test/audit"
    assert second.events == frozenset({"*"})
    assert second.method == "POST"
    assert second.headers == {}
    assert second.secret is None
    assert second.timeout_seconds == 20
    assert second.retries == 5
    assert second.gate is False
    assert second.gate_failure == "block"
    assert second.payload is None


async def test_delivery_client_env_defaults_to_os_environ(aiohttp_session, monkeypatch) -> None:
    monkeypatch.setenv("USHER_TEST_WEBHOOK_BASE", "https://env.test")
    monkeypatch.setenv("USHER_TEST_WEBHOOK_TOKEN", "env-token")
    rows = [
        _row(
            url="${USHER_TEST_WEBHOOK_BASE}/hook",
            events='["*"]',
            headers=json.dumps({"Authorization": "Bearer ${USHER_TEST_WEBHOOK_TOKEN}"}),
        )
    ]
    hooks = hooks_from_rows(rows)
    assert hooks[0].url == "${USHER_TEST_WEBHOOK_BASE}/hook"
    client = WebhookDeliveryClient(aiohttp_session)
    with aioresponses() as mocked:
        mocked.post("https://env.test/hook", body="ok", status=200)
        response = await client.send(
            hooks[0], "{}", event_id="evt_env", delivery_id="dlv_env", attempt=1
        )
    assert response.ok is True
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["headers"]["Authorization"] == "Bearer env-token"


async def test_delivery_client_expands_env_at_delivery(aiohttp_session) -> None:
    hook = _hook(
        url="${HOOK_BASE}/hook",
        headers={"Authorization": "Bearer ${HOOK_TOKEN}", "X-Static": "yes"},
        secret="${HOOK_SECRET}",
    )
    client = WebhookDeliveryClient(aiohttp_session)
    body = '{"hello": "world"}'
    with aioresponses() as mocked:
        mocked.post("https://hooks.test/hook", body="ok", status=200)
        response = await client.send(
            hook,
            body,
            event_id="evt_expand",
            delivery_id="dlv_expand",
            attempt=1,
            event_type="user.mapped",
            env={
                "HOOK_BASE": "https://hooks.test",
                "HOOK_TOKEN": "expanded-token",
                "HOOK_SECRET": "expanded-secret",
            },
        )
    assert response.ok is True
    assert str(list(mocked.requests.keys())[0][1]) == "https://hooks.test/hook"
    request = list(mocked.requests.values())[0][0]
    headers = request.kwargs["headers"]
    assert headers["Authorization"] == "Bearer expanded-token"
    assert headers["X-Static"] == "yes"
    assert headers["X-Usherr-Signature"] == sign_body(body.encode("utf-8"), "expanded-secret")


def test_hooks_from_rows_filters_disabled_and_orders_by_id() -> None:
    rows = [
        _row(id=4, name="c", enabled=1, events='["*"]'),
        _row(id=1, name="off-int", enabled=0, events='["*"]'),
        _row(id=5, name="d", enabled="true", events='["*"]'),
        _row(id=2, name="a", enabled=1, events='["*"]'),
        _row(id=6, name="e", enabled="false", events='["*"]'),
        _row(id=7, name="f", enabled=False, events='["*"]'),
        _row(id=3, name="b", enabled="1", events='["*"]'),
    ]
    hooks = hooks_from_rows(rows)
    assert [hook.name for hook in hooks] == ["a", "b", "c", "d"]


def test_hooks_from_rows_unseals_encrypted_secret_and_headers() -> None:
    store = SecretStore(TEST_KEY)
    encrypted_secret = store.encrypt("sign-secret")
    sealed_header = seal_header_value("Bearer token", store)
    assert isinstance(sealed_header, dict)
    rows = [
        _row(
            id=1,
            name="encrypted",
            headers=json.dumps(
                {
                    "Authorization": sealed_header,
                    "X-Plain": "plain",
                }
            ),
            secret=encrypted_secret,
        ),
        _row(
            id=2,
            name="flagged",
            url="https://hooks.test/flagged",
            secret=encrypted_secret,
            secret_encrypted=1,
        ),
    ]
    hooks = hooks_from_rows(rows, secrets=store)
    assert hooks[0].secret == "sign-secret"
    assert hooks[0].headers == {"Authorization": "Bearer token", "X-Plain": "plain"}
    assert hooks[1].secret == "sign-secret"


def test_hooks_from_rows_encrypted_secret_without_key_raises() -> None:
    encrypted_secret = SecretStore(TEST_KEY).encrypt("top-secret")
    with pytest.raises(ValueError) as exc_info:
        hooks_from_rows([_row(secret=encrypted_secret)])
    message = str(exc_info.value)
    assert "secret" in message
    assert "top-secret" not in message


def test_seal_and_unseal_header_value_round_trip() -> None:
    store = SecretStore(TEST_KEY)
    sealed = seal_header_value("Bearer token", store)
    assert isinstance(sealed, dict)
    assert "Bearer token" not in json.dumps(sealed)
    assert unseal_header_value(sealed, store) == "Bearer token"
    assert seal_header_value("", store) == ""
    plain_store = SecretStore()
    assert seal_header_value("plain", plain_store) == "plain"
    assert unseal_header_value("plain", plain_store) == "plain"
    with pytest.raises(ValueError):
        unseal_header_value(sealed, plain_store)
    with pytest.raises(ValueError):
        unseal_header_value({"__encrypted__": 5}, store)
    with pytest.raises(ValueError):
        unseal_header_value(5, store)
    ciphertext = store.encrypt("via-string")
    assert unseal_header_value(ciphertext, store) == "via-string"


async def test_missing_env_vars_fail_at_delivery_without_leaking_values(
    aiohttp_session,
) -> None:
    rows = [
        _row(
            name="bad-env",
            url="${MISSING_BASE}/hook",
            events='["*"]',
            headers=json.dumps({"Authorization": "Bearer ${MISSING_TOKEN}"}),
            secret="${MISSING_SECRET}",
        )
    ]
    hooks = hooks_from_rows(rows)
    assert len(hooks) == 1
    assert hooks[0].url == "${MISSING_BASE}/hook"
    client = WebhookDeliveryClient(aiohttp_session)
    response = await client.send(
        hooks[0],
        "{}",
        event_id="evt_missing",
        delivery_id="dlv_missing",
        attempt=1,
        env={"UNUSED_SECRET": "do-not-leak-value"},
    )
    assert response.ok is False
    assert response.status is None
    assert response.error is not None
    assert "MISSING_BASE" in response.error
    assert "do-not-leak-value" not in response.error


def test_hooks_from_rows_with_errors_skips_bad_hooks_and_keeps_good_ones() -> None:
    rows = [
        _row(id=1, name="bad", url="ftp://bad.test/hook", events='["*"]'),
        _row(id=2, name="good", url="https://hooks.test/good", events='["*"]'),
        _row(
            id=3,
            name="bad-secret",
            url="https://hooks.test/secret",
            events='["*"]',
            secret="v1:bad:cipher",
        ),
    ]
    hooks, errors = hooks_from_rows_with_errors(rows)
    assert [hook.name for hook in hooks] == ["good"]
    assert any("url must be an http(s) URL" in error for error in errors)
    assert any("secret" in error for error in errors)


def test_hooks_from_rows_validation_aggregates_errors() -> None:
    rows = [
        _row(
            id=1,
            name="one",
            url="ftp://bad.test/hook",
            events='["not.an.event"]',
            method="DELETE",
            headers='{"X-Num": 123}',
            secret=42,
            timeout_seconds="20",
            retries=-1,
            gate="yes",
            gate_failure="explode",
            payload='{"broken": "${event.type"}',
        ),
        _row(id=2, name="one", url="https://hooks.test/two", events="[]"),
    ]
    with pytest.raises(ValueError) as exc_info:
        hooks_from_rows(rows, env={})
    joined = str(exc_info.value)
    assert "url must be an http(s) URL" in joined
    assert "invalid event 'not.an.event'" in joined
    assert "method must be one of GET, POST, PUT, PATCH" in joined
    assert "header 'X-Num'" in joined
    assert "secret must be a string" in joined
    assert "timeout_seconds must be a non-negative integer" in joined
    assert "retries must be a non-negative integer" in joined
    assert "gate must be a boolean" in joined
    assert "gate_failure must be 'block' or 'continue'" in joined
    assert "malformed template syntax" in joined
    assert "duplicate hook name 'one'" in joined
    assert "events must not be empty" in joined


def test_hooks_from_rows_errors_for_missing_fields_and_bad_types() -> None:
    rows = [
        _row(
            id=1,
            name=123,
            events='{"a": 1}',
            headers="[a, b]",
            timeout_seconds=True,
            retries=1.5,
            gate_failure=7,
        ),
        _row(id=2, name="", url=123, events="[5]"),
        _row(id=3, name="missing-events", url="https://hooks.test/missing", events=None),
    ]
    with pytest.raises(ValueError) as exc_info:
        hooks_from_rows(rows, env={})
    joined = str(exc_info.value)
    assert "name is required" in joined
    assert "events must be a list of event names" in joined
    assert "events is required" in joined
    assert "headers must be a mapping" in joined
    assert "timeout_seconds must be a non-negative integer" in joined
    assert "retries must be a non-negative integer" in joined
    assert "gate_failure must be 'block' or 'continue'" in joined
    assert "url is required" in joined
    assert "invalid event 5" in joined


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "get"])
def test_hooks_from_rows_methods(method: str) -> None:
    hooks = hooks_from_rows([_row(method=method, events='["*"]')])
    assert hooks[0].method == method.upper()


@pytest.mark.parametrize("name", ["bad name", "bad/name", "bad:name", "bad?name"])
def test_hooks_from_rows_rejects_invalid_hook_names(name: str) -> None:
    with pytest.raises(ValueError) as exc_info:
        hooks_from_rows([_row(name=name, events='["*"]')], env={})
    assert "name must match" in str(exc_info.value)


def test_hooks_from_rows_accepts_valid_hook_name_characters() -> None:
    hooks = hooks_from_rows([_row(name="hook_1.test-2", events='["*"]')])
    assert hooks[0].name == "hook_1.test-2"


def test_hooks_from_rows_allows_zero_timeout_and_retries() -> None:
    hooks = hooks_from_rows([_row(name="zero", events='["*"]', timeout_seconds=0, retries=0)])
    assert hooks[0].timeout_seconds == 0
    assert hooks[0].retries == 0


def test_hooks_from_rows_events_single_string_event() -> None:
    hooks = hooks_from_rows([_row(name="single", events="user.mapped")])
    assert hooks[0].events == frozenset({"user.mapped"})


async def test_url_is_validated_after_env_expansion_at_delivery(aiohttp_session) -> None:
    hooks = hooks_from_rows([_row(name="bad", url="${BASE}", events='["*"]')])
    assert hooks[0].url == "${BASE}"
    client = WebhookDeliveryClient(aiohttp_session)
    response = await client.send(
        hooks[0],
        "{}",
        event_id="evt_bad_url",
        delivery_id="dlv_bad_url",
        attempt=1,
        env={"BASE": "not a url"},
    )
    assert response.ok is False
    assert response.error is not None
    assert "http(s) URL" in response.error


def test_hooks_from_rows_payload_plain_string_template() -> None:
    hooks = hooks_from_rows([_row(events='["*"]', payload="${event.type}")])
    assert hooks[0].payload == "${event.type}"


def _envelope() -> dict[str, Any]:
    return {
        "id": "evt_abc",
        "type": "onboarding.requested",
        "created_at": "2026-01-01T12:00:00+00:00",
        "data": {
            "discord": {"id": "123", "username": "alice", "roles": [1, 2]},
            "guestpass": False,
            "duration": 3600,
            "meta": {"nested": "value"},
            "files": [{"name": "a"}],
            "nothing": None,
        },
    }


def test_render_payload_default_envelope() -> None:
    envelope = _envelope()
    rendered = render_payload(None, envelope)
    assert isinstance(rendered, str)
    assert json.loads(rendered) == envelope


def test_render_payload_custom_template() -> None:
    template = {
        "event": "${event.type}",
        "id": "${event.id}",
        "created": "${event.created_at}",
        "discord_id": "${data.discord.id}",
        "username": "user ${data.discord.username} (#${data.discord.id})",
        "bool_text": "${data.guestpass}",
        "first_role": "${data.discord.roles.0}",
        "first_file": "${data.files.0.name}",
        "nested": {"meta": "${data.meta.nested}"},
        "items": ["${data.discord.id}", 7, None],
        "number": 5,
        "static": "plain",
    }
    rendered = render_payload(template, _envelope())
    assert rendered == {
        "event": "onboarding.requested",
        "id": "evt_abc",
        "created": "2026-01-01T12:00:00+00:00",
        "discord_id": "123",
        "username": "user alice (#123)",
        "bool_text": False,
        "first_role": 1,
        "first_file": "a",
        "nested": {"meta": "value"},
        "items": ["123", 7, None],
        "number": 5,
        "static": "plain",
    }


def test_render_payload_typed_single_placeholders() -> None:
    envelope = _envelope()
    template = {
        "bool": "${data.guestpass}",
        "int": "${data.duration}",
        "dict": "${data.meta}",
        "list": "${data.discord.roles}",
        "null": "${data.nothing}",
        "string": "${event.id}",
    }
    rendered = render_payload(template, envelope)
    assert rendered["bool"] is False
    assert rendered["int"] == 3600
    assert rendered["dict"] == {"nested": "value"}
    assert rendered["list"] == [1, 2]
    assert rendered["null"] is None
    assert rendered["string"] == "evt_abc"


def test_render_payload_missing_paths_warn_and_render_empty(caplog) -> None:
    envelope = _envelope()
    with caplog.at_level("WARNING", logger="usherr.clients.webhooks"):
        rendered = render_payload(
            {
                "missing": "${data.nope}",
                "missing_nested": "${event.missing.deep}",
                "embedded": "x-${data.nope}-y",
                "unknown_root": "${bogus.path}",
            },
            envelope,
        )
    assert rendered == {
        "missing": "",
        "missing_nested": "",
        "embedded": "x--y",
        "unknown_root": "",
    }
    assert "webhook payload path" in caplog.text
    assert "data.nope" in caplog.text


def test_render_payload_scalar_template_returned_as_is() -> None:
    assert render_payload(42, _envelope()) == 42
    assert render_payload(True, _envelope()) is True
    assert render_payload(["abc"], _envelope()) == ["abc"]


def test_render_payload_list_index_out_of_range_warns() -> None:
    rendered = render_payload({"role": "${data.discord.roles.9}"}, _envelope())
    assert rendered == {"role": ""}


def test_sign_body_known_vector() -> None:
    body = b'{"event":"user.mapped","id":"evt_123"}'
    secret = "test-secret"
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    assert sign_body(body, secret) == expected
    assert sign_body(body, secret).startswith("sha256=")
    assert len(sign_body(body, secret)) == len("sha256=") + 64


async def test_delivery_client_success_headers_signature_and_raw_body(
    aiohttp_session, caplog
) -> None:
    hook = _hook(
        headers={"Authorization": "Bearer super-secret-header", "X-Custom": "1"},
        secret="signing-secret",
        timeout_seconds=7,
        method="PUT",
    )
    client = WebhookDeliveryClient(aiohttp_session)
    body = '{"hello": "world"}'
    with caplog.at_level("DEBUG"), aioresponses() as mocked:
        mocked.put(hook.url, body="ok", status=200)
        response = await client.send(
            hook,
            body,
            event_id="evt_1",
            delivery_id="dlv_1",
            attempt=2,
            event_type="user.mapped",
        )
    assert response == DeliveryResponse(ok=True, status=200, text="ok", error=None)
    request = list(mocked.requests.values())[0][0]
    assert request.kwargs["data"] == body.encode("utf-8")
    assert request.kwargs["timeout"].total == 7
    headers = request.kwargs["headers"]
    assert headers["Content-Type"] == "application/json"
    assert headers["X-Custom"] == "1"
    assert headers["Authorization"] == "Bearer super-secret-header"
    assert headers["X-Usherr-Event"] == "user.mapped"
    assert headers["X-Usherr-Event-Id"] == "evt_1"
    assert headers["X-Usherr-Delivery"] == "dlv_1"
    assert headers["X-Usherr-Attempt"] == "2"
    assert headers["X-Usherr-Signature"] == sign_body(body.encode("utf-8"), "signing-secret")
    assert "super-secret-header" not in caplog.text
    assert "signing-secret" not in caplog.text


async def test_delivery_client_no_secret_no_signature_and_empty_204(aiohttp_session) -> None:
    hook = _hook(method="GET")
    client = WebhookDeliveryClient(aiohttp_session)
    with aioresponses() as mocked:
        mocked.get(hook.url, body="", status=204)
        response = await client.send(
            hook,
            "",
            event_id="evt_2",
            delivery_id="dlv_2",
            attempt=1,
            event_type="member.left",
        )
    assert response == DeliveryResponse(ok=True, status=204, text="", error=None)
    headers = list(mocked.requests.values())[0][0].kwargs["headers"]
    assert "X-Usherr-Signature" not in headers
    assert headers["X-Usherr-Event"] == "member.left"
    assert headers["X-Usherr-Event-Id"] == "evt_2"


async def test_delivery_client_non_2xx_short_error_and_truncated_text(
    aiohttp_session, caplog
) -> None:
    hook = _hook(headers={"Authorization": "Bearer hidden-token"})
    client = WebhookDeliveryClient(aiohttp_session)
    body = "x" * 300 + "TAIL_SHOULD_NOT_BE_IN_ERROR"
    with caplog.at_level("DEBUG"), aioresponses() as mocked:
        mocked.post(hook.url, body=body, status=503)
        response = await client.send(hook, "{}", event_id="evt_3", delivery_id="dlv_3", attempt=1)
    assert response.ok is False
    assert response.status == 503
    assert response.text == body
    assert response.error is not None
    assert response.error.startswith("HTTP 503: xxxx")
    assert "TAIL_SHOULD_NOT_BE_IN_ERROR" not in response.error
    assert len(response.error) <= 200
    assert "hidden-token" not in caplog.text


async def test_delivery_client_non_2xx_empty_body_error(aiohttp_session) -> None:
    hook = _hook()
    client = WebhookDeliveryClient(aiohttp_session)
    with aioresponses() as mocked:
        mocked.post(hook.url, body="", status=404)
        response = await client.send(hook, "{}", event_id="evt_4", delivery_id="dlv_4", attempt=1)
    assert response.ok is False
    assert response.status == 404
    assert response.error == "HTTP 404"


async def test_delivery_client_caps_response_text(aiohttp_session) -> None:
    hook = _hook()
    client = WebhookDeliveryClient(aiohttp_session)
    body = "y" * (MAX_RESPONSE_TEXT + 123)
    with aioresponses() as mocked:
        mocked.post(hook.url, body=body, status=200)
        response = await client.send(hook, "{}", event_id="evt_5", delivery_id="dlv_5", attempt=1)
    assert response.ok is True
    assert len(response.text) == MAX_RESPONSE_TEXT


async def test_delivery_client_large_relay_file_round_trip(aiohttp_session) -> None:
    assert MAX_RESPONSE_TEXT >= 12 * 1024 * 1024
    hook = _hook()
    client = WebhookDeliveryClient(aiohttp_session)
    content = b"z" * (2 * 1024 * 1024)
    payload = {
        "dm_message": "large relay",
        "dm_files": [
            {
                "filename": "large.conf",
                "content_base64": base64.b64encode(content).decode("ascii"),
            }
        ],
    }
    body = json.dumps(payload)
    assert len(body) > 2 * 1024 * 1024
    assert len(body) < MAX_RESPONSE_TEXT
    with aioresponses() as mocked:
        mocked.post(hook.url, body=body, status=200)
        response = await client.send(
            hook, "{}", event_id="evt_large", delivery_id="dlv_large", attempt=1
        )
    assert response.ok is True
    assert len(response.text) == len(body)
    relay = parse_relay(response.text)
    assert relay is not None
    assert relay.dm_message == "large relay"
    assert len(relay.dm_files) == 1
    assert relay.dm_files[0].filename == "large.conf"
    assert relay.dm_files[0].content == content


async def test_delivery_client_timeout_and_network_errors(aiohttp_session) -> None:
    hook = _hook()
    client = WebhookDeliveryClient(aiohttp_session)
    with aioresponses() as mocked:
        mocked.post(hook.url, exception=TimeoutError())
        response = await client.send(hook, "{}", event_id="evt_6", delivery_id="dlv_6", attempt=1)
    assert response.ok is False
    assert response.status is None
    assert response.text == ""
    assert response.error is not None
    assert "TimeoutError" in response.error

    with aioresponses() as mocked:
        mocked.post(
            hook.url,
            exception=aiohttp.ClientConnectionError("connection refused"),
        )
        response2 = await client.send(hook, "{}", event_id="evt_7", delivery_id="dlv_7", attempt=1)
    assert response2.ok is False
    assert response2.status is None
    assert "ClientConnectionError" in (response2.error or "")


def test_parse_relay_empty_or_non_json_returns_none() -> None:
    assert parse_relay("") is None
    assert parse_relay("   ") is None
    assert parse_relay("not json") is None
    assert parse_relay("[]") is None
    assert parse_relay('"text"') is None
    assert parse_relay("{}") is None
    assert parse_relay(json.dumps({"other": "value"})) is None
    assert parse_relay(json.dumps({"dm_message": "", "dm_files": []})) is None
    assert parse_relay(json.dumps({"dm_message": 123, "dm_files": "bad"})) is None


def test_parse_relay_message_and_files() -> None:
    content = b"client config"
    payload = {
        "dm_message": "Hello there",
        "ignored_key": "ignored",
        "dm_files": [
            {
                "filename": "usherr.conf",
                "content_base64": base64.b64encode(content).decode("ascii"),
                "extra": "ignored",
            }
        ],
    }
    relay = parse_relay(json.dumps(payload))
    assert relay is not None
    assert relay.dm_message == "Hello there"
    assert len(relay.dm_files) == 1
    assert relay.dm_files[0].filename == "usherr.conf"
    assert relay.dm_files[0].content == content


def test_parse_relay_truncates_message_to_1900_chars() -> None:
    relay = parse_relay(json.dumps({"dm_message": "m" * 2500}))
    assert relay is not None
    assert len(relay.dm_message) == 1900


def test_parse_relay_rejects_bad_files_but_keeps_valid_ones(caplog) -> None:
    valid = base64.b64encode(b"ok").decode("ascii")
    payload = {
        "dm_message": "hi",
        "dm_files": [
            {"filename": "../evil.conf", "content_base64": valid},
            {"filename": "a/b.conf", "content_base64": valid},
            {"filename": "a\\b.conf", "content_base64": valid},
            {"filename": "", "content_base64": valid},
            {"filename": "..", "content_base64": valid},
            {"filename": "bad\x01.conf", "content_base64": valid},
            {"filename": "badbase64.conf", "content_base64": "!!!not-base64!!!"},
            {"filename": "newline.conf", "content_base64": "aGVs\nbG8="},
            {"filename": 5, "content_base64": valid},
            {"filename": "missing.conf"},
            "not-a-mapping",
            {"filename": "good.conf", "content_base64": valid},
        ],
    }
    with caplog.at_level("WARNING", logger="usherr.clients.webhooks"):
        relay = parse_relay(json.dumps(payload))
    assert relay is not None
    assert [f.filename for f in relay.dm_files] == ["good.conf"]
    assert relay.dm_files[0].content == b"ok"
    assert "invalid filename" in caplog.text
    assert "invalid base64" in caplog.text


def test_parse_relay_max_files_limit(caplog) -> None:
    content = base64.b64encode(b"x").decode("ascii")
    payload = {
        "dm_files": [{"filename": f"f{i}.conf", "content_base64": content} for i in range(6)]
    }
    with caplog.at_level("WARNING", logger="usherr.clients.webhooks"):
        relay = parse_relay(json.dumps(payload))
    assert relay is not None
    assert [f.filename for f in relay.dm_files] == [f"f{i}.conf" for i in range(5)]
    assert "max files" in caplog.text

    relay_custom = parse_relay(json.dumps(payload), max_files=2)
    assert relay_custom is not None
    assert [f.filename for f in relay_custom.dm_files] == ["f0.conf", "f1.conf"]


def test_parse_relay_total_size_limit_skips_oversized_keeps_small(caplog) -> None:
    small = base64.b64encode(b"1234").decode("ascii")
    large = base64.b64encode(b"1234567890").decode("ascii")
    payload = {
        "dm_files": [
            {"filename": "small.conf", "content_base64": small},
            {"filename": "large.conf", "content_base64": large},
            {"filename": "small2.conf", "content_base64": small},
        ]
    }
    with caplog.at_level("WARNING", logger="usherr.clients.webhooks"):
        relay = parse_relay(json.dumps(payload), max_total_bytes=8)
    assert relay is not None
    assert [f.filename for f in relay.dm_files] == ["small.conf", "small2.conf"]
    assert "total size limit" in caplog.text


def test_parse_relay_exact_size_limit_accepted() -> None:
    encoded = base64.b64encode(b"12345678").decode("ascii")
    payload = {"dm_files": [{"filename": "exact.conf", "content_base64": encoded}]}
    relay = parse_relay(json.dumps(payload), max_total_bytes=8)
    assert relay is not None
    assert relay.dm_files[0].content == b"12345678"
    assert parse_relay(json.dumps(payload), max_total_bytes=7) is None


def test_parse_relay_files_only_and_message_only() -> None:
    encoded = base64.b64encode(b"x").decode("ascii")
    files_only = parse_relay(
        json.dumps({"dm_files": [{"filename": "a.conf", "content_base64": encoded}]})
    )
    assert files_only is not None
    assert files_only.dm_message == ""
    assert len(files_only.dm_files) == 1
    message_only = parse_relay(json.dumps({"dm_message": "only message"}))
    assert message_only is not None
    assert message_only.dm_files == ()
