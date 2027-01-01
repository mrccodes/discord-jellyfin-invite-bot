"""AES-256-GCM secret storage helpers and operator key validation."""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import secrets as stdlib_secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_KEY_ALPHABET_RE = re.compile(r"^[A-Za-z0-9+/=_-]{32}$")
_KEY_LENGTH = 32


class SecretKeyError(ValueError):
    """Invalid or missing encryption key / encrypted payload."""


def validate_key(key: str) -> str:
    """Validate an operator-provided 32-character base64-style encryption key."""
    if not isinstance(key, str):
        raise SecretKeyError(
            "encryption key must be exactly 32 characters from the base64 alphabet"
        )
    candidate = key.strip()
    if len(candidate) != _KEY_LENGTH or not _KEY_ALPHABET_RE.match(candidate):
        raise SecretKeyError(
            "encryption key must be exactly 32 characters from the base64 alphabet "
            "(A-Z, a-z, 0-9, +, /, =, _, -)"
        )
    return candidate


def generate_key_candidate() -> str:
    """Return a fresh 32-character base64-style key candidate for UI display only."""
    return stdlib_secrets.token_urlsafe(24)


class SecretStore:
    """Optional AES-256-GCM encryption for sensitive settings values."""

    def __init__(self, encryption_key: str | None = None) -> None:
        self._key_text: str | None = validate_key(encryption_key) if encryption_key else None
        self._aead: AESGCM | None = None
        if self._key_text is not None:
            derived = hashlib.sha256(self._key_text.encode("utf-8")).digest()
            self._aead = AESGCM(derived)

    @property
    def enabled(self) -> bool:
        return self._aead is not None

    def encrypt(self, value: str) -> str:
        if self._aead is None:
            raise SecretKeyError("encryption is not configured (no encryption key provided)")
        nonce = os.urandom(12)
        ciphertext = self._aead.encrypt(nonce, value.encode("utf-8"), None)
        return (
            "v1:"
            + base64.b64encode(nonce).decode("ascii")
            + ":"
            + base64.b64encode(ciphertext).decode("ascii")
        )

    def decrypt(self, value: str) -> str:
        if self._aead is None:
            raise SecretKeyError("cannot decrypt: encryption key is not configured")
        if not isinstance(value, str) or not value.startswith("v1:"):
            raise SecretKeyError("invalid encrypted value format")
        parts = value.split(":")
        if len(parts) != 3:
            raise SecretKeyError("invalid encrypted value format")
        try:
            nonce = base64.b64decode(parts[1], validate=True)
            ciphertext = base64.b64decode(parts[2], validate=True)
        except (binascii.Error, ValueError) as exc:
            raise SecretKeyError("invalid encrypted value encoding") from exc
        if len(nonce) != 12:
            raise SecretKeyError("invalid encrypted nonce length")
        try:
            plaintext = self._aead.decrypt(nonce, ciphertext, None)
        except InvalidTag as exc:
            raise SecretKeyError("could not decrypt value (invalid key or tampered data)") from exc
        except Exception as exc:  # noqa: BLE001 - cryptography backend errors
            raise SecretKeyError("could not decrypt value") from exc
        try:
            return plaintext.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SecretKeyError("decrypted value is not valid UTF-8") from exc

    def seal(self, value: str | None) -> tuple[str | None, int]:
        if self.enabled and value:
            return self.encrypt(value), 1
        return value, 0

    def unseal(self, value: str | None, encrypted: int = False) -> str | None:
        if encrypted:
            if value is None:
                raise SecretKeyError("encrypted value is missing")
            return self.decrypt(value)
        return value

    def mask(self, value: str | None) -> str:
        if not value:
            return ""
        if len(value) > 4:
            return "••••" + value[-4:]
        return "••••"
