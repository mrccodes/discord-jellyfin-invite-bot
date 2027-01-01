from __future__ import annotations

import base64
import hashlib

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from usherr.secrets import (
    SecretKeyError,
    SecretStore,
    generate_key_candidate,
    validate_key,
)

KEY = "A" * 32
OTHER_KEY = "B" * 32


def test_validate_key_accepts_base64_alphabet_and_strips() -> None:
    for key in (
        "A" * 32,
        "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6",
        "abc+/=_-" + "x" * 24,
        "  " + KEY + "  ",
    ):
        assert validate_key(key) == key.strip()


@pytest.mark.parametrize(
    "bad",
    [
        None,
        123,
        "",
        "short",
        "A" * 31,
        "A" * 33,
        "!" * 32,
        "A" * 31 + " ",
        "é" * 32,
    ],
)
def test_validate_key_rejects_invalid_keys(bad) -> None:
    with pytest.raises(SecretKeyError):
        validate_key(bad)


def test_generate_key_candidate_is_valid_and_random() -> None:
    first = generate_key_candidate()
    second = generate_key_candidate()
    assert len(first) == 32
    assert validate_key(first) == first
    assert first != second


def test_secret_store_disabled_without_key() -> None:
    store = SecretStore()
    assert store.enabled is False
    with pytest.raises(SecretKeyError, match="no encryption key"):
        store.encrypt("value")
    with pytest.raises(SecretKeyError, match="not configured"):
        store.decrypt("v1:abc:def")
    assert store.seal("plain") == ("plain", 0)
    assert store.seal(None) == (None, 0)
    assert store.unseal("plain", 0) == "plain"
    with pytest.raises(SecretKeyError):
        store.unseal("v1:abc:def", 1)


def test_encrypt_decrypt_round_trip_and_random_nonce() -> None:
    store = SecretStore(KEY)
    assert store.enabled is True
    first = store.encrypt("super-secret-value")
    second = store.encrypt("super-secret-value")
    assert first.startswith("v1:")
    assert first != second
    assert len(first.split(":")) == 3
    assert store.decrypt(first) == "super-secret-value"
    assert store.decrypt(second) == "super-secret-value"
    assert "super-secret-value" not in first


def test_tampered_or_wrong_key_ciphertext_is_rejected() -> None:
    store = SecretStore(KEY)
    ciphertext = store.encrypt("secret")
    with pytest.raises(SecretKeyError, match="invalid key or tampered data"):
        SecretStore(OTHER_KEY).decrypt(ciphertext)

    prefix, nonce_b64, data_b64 = ciphertext.split(":")
    raw = bytearray(base64.b64decode(data_b64))
    raw[0] ^= 0xFF
    tampered = f"{prefix}:{nonce_b64}:{base64.b64encode(bytes(raw)).decode('ascii')}"
    with pytest.raises(SecretKeyError, match="invalid key or tampered data"):
        store.decrypt(tampered)

    tampered_nonce = f"{prefix}:{base64.b64encode(b'0' * 12).decode('ascii')}:{data_b64}"
    with pytest.raises(SecretKeyError):
        store.decrypt(tampered_nonce)


@pytest.mark.parametrize(
    "value",
    [
        "not-encrypted",
        "v1:only-two",
        "v1:a:b:c",
        "v1:!!!:!!!",
        "v1:" + base64.b64encode(b"short").decode("ascii") + ":AAAA",
    ],
)
def test_decrypt_malformed_values(value: str) -> None:
    store = SecretStore(KEY)
    with pytest.raises(SecretKeyError):
        store.decrypt(value)


def test_decrypt_non_utf8_payload_and_unexpected_backend_error() -> None:
    aead = AESGCM(hashlib.sha256(KEY.encode("utf-8")).digest())
    nonce = b"0" * 12
    ct = aead.encrypt(nonce, b"\xff\xfe", None)
    value = (
        "v1:" + base64.b64encode(nonce).decode("ascii") + ":" + base64.b64encode(ct).decode("ascii")
    )
    with pytest.raises(SecretKeyError, match="not valid UTF-8"):
        SecretStore(KEY).decrypt(value)


def test_seal_unseal_and_mask() -> None:
    store = SecretStore(KEY)
    sealed, encrypted = store.seal("secret-value")
    assert encrypted == 1
    assert sealed is not None and sealed.startswith("v1:")
    assert store.unseal(sealed, 1) == "secret-value"
    assert store.unseal(None, 0) is None
    assert store.seal("") == ("", 0)

    assert store.mask(None) == ""
    assert store.mask("") == ""
    assert store.mask("abc") == "••••"
    assert store.mask("abcd") == "••••"
    assert store.mask("abcdef") == "••••cdef"
