"""The one encrypted secret core keeps in Postgres: the Telegram bot token, AES-256-GCM.

The key is `WM_SECRET_KEY` (32 bytes, base64url, padding optional) in core's env and nowhere
else. A blob is nonce(12) || ciphertext || tag. Nothing else in core encrypts or decrypts.
"""

import base64
import os
import re

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

AAD = b"telegram_bot:v1"
KEY_ENV = "WM_SECRET_KEY"
KEY_BYTES = 32
NONCE_BYTES = 12

_BASE64URL = re.compile(r"[A-Za-z0-9_-]+={0,2}")


def key() -> bytes | None:
    """The key from the env, or None when it is unset, not base64url or not 32 bytes."""
    raw = os.environ.get(KEY_ENV, "").strip()
    if not _BASE64URL.fullmatch(raw):
        return None
    unpadded = raw.rstrip("=")
    try:
        decoded = base64.urlsafe_b64decode(unpadded + "=" * (-len(unpadded) % 4))
    except ValueError:
        return None
    return decoded if len(decoded) == KEY_BYTES else None


def encrypt(token: str) -> bytes:
    """The token sealed with the env key. Raises ValueError when there is no usable key, so a
    caller checks `key()` first."""
    current = key()
    if current is None:
        raise ValueError(f"{KEY_ENV} is not set to 32 bytes of base64url")
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(current).encrypt(nonce, token.encode(), AAD)


def decrypt(blob: bytes) -> str | None:
    """The token, or None when there is no key, the key is another one or the blob was
    changed."""
    current = key()
    if current is None or blob is None or len(blob) <= NONCE_BYTES:
        return None
    try:
        plain = AESGCM(current).decrypt(bytes(blob[:NONCE_BYTES]), bytes(blob[NONCE_BYTES:]), AAD)
    except InvalidTag:
        return None
    return plain.decode()
