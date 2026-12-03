"""Encryption at rest for third-party credentials (AES-256-GCM).

The key is derived from ``SECRETS_KEY``. Each ciphertext is bound to its owner (associated data), so a
row copied onto another owner's record does not decrypt.
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import get_settings

_VERSION = "v1"


class SecretError(Exception):
    pass


def _key() -> bytes:
    return hashlib.sha256(("acos-secrets:" + get_settings().secrets_key).encode()).digest()


def encrypt(plaintext: str, *, bound_to: str) -> str:
    nonce = os.urandom(12)
    sealed = AESGCM(_key()).encrypt(nonce, plaintext.encode(), bound_to.encode())
    return f"{_VERSION}:{base64.b64encode(nonce + sealed).decode()}"


def decrypt(token: str, *, bound_to: str) -> str:
    try:
        version, payload = token.split(":", 1)
        if version != _VERSION:
            raise SecretError("Unknown secret format")
        raw = base64.b64decode(payload)
        return AESGCM(_key()).decrypt(raw[:12], raw[12:], bound_to.encode()).decode()
    except (ValueError, InvalidTag) as exc:
        raise SecretError("Stored credential cannot be decrypted (was SECRETS_KEY changed?)") from exc


def hint(secret: str) -> str:
    return "…" + secret[-4:] if len(secret) > 8 else "…"
