import base64
import os

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from helpers import BOT_TOKEN as TOKEN
from helpers import SECRET_KEY

from wm_core import secrets


@pytest.fixture(autouse=True)
def secret_key(monkeypatch):
    monkeypatch.setenv("WM_SECRET_KEY", SECRET_KEY)


def test_round_trip():
    blob = secrets.encrypt(TOKEN)
    assert TOKEN.encode() not in blob
    assert len(blob) == 12 + len(TOKEN) + 16
    assert secrets.decrypt(blob) == TOKEN


def test_each_encryption_uses_a_fresh_nonce():
    blobs = [secrets.encrypt(TOKEN) for _ in range(20)]
    assert len({blob[:12] for blob in blobs}) == 20
    assert {secrets.decrypt(blob) for blob in blobs} == {TOKEN}


def test_tampered_ciphertext_is_refused():
    blob = bytearray(secrets.encrypt(TOKEN))
    for index in (0, 12, len(blob) - 1):
        changed = bytearray(blob)
        changed[index] ^= 1
        assert secrets.decrypt(bytes(changed)) is None
    assert secrets.decrypt(bytes(blob[:12])) is None
    assert secrets.decrypt(b"") is None


def test_wrong_aad_is_refused():
    nonce = os.urandom(12)
    other = nonce + AESGCM(secrets.key()).encrypt(nonce, TOKEN.encode(), b"telegram_bot:v2")
    assert secrets.decrypt(other) is None


def test_another_key_cannot_read_the_blob(monkeypatch):
    blob = secrets.encrypt(TOKEN)
    monkeypatch.setenv("WM_SECRET_KEY", base64.urlsafe_b64encode(bytes(32)).decode())
    assert secrets.decrypt(blob) is None


def test_key_accepts_padded_and_unpadded_base64url(monkeypatch):
    raw = bytes(range(32))
    padded = base64.urlsafe_b64encode(raw).decode()
    assert padded.endswith("=")
    for value in (padded, padded.rstrip("="), f" {padded}\n"):
        monkeypatch.setenv("WM_SECRET_KEY", value)
        assert secrets.key() == raw
    url_only = bytes([0xFB, 0xFF] * 16)
    monkeypatch.setenv("WM_SECRET_KEY", base64.urlsafe_b64encode(url_only).decode())
    assert secrets.key() == url_only


@pytest.mark.parametrize("value", [
    None, "", "short",
    base64.urlsafe_b64encode(bytes(31)).decode(),
    base64.urlsafe_b64encode(bytes(33)).decode(),
    base64.b64encode(bytes([0xFB, 0xFF] * 16)).decode(),
    "A" * 42 + "!",
])
def test_short_or_missing_key_is_none(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("WM_SECRET_KEY", raising=False)
    else:
        monkeypatch.setenv("WM_SECRET_KEY", value)
    assert secrets.key() is None
    assert secrets.decrypt(bytes(64)) is None
    with pytest.raises(ValueError):
        secrets.encrypt(TOKEN)
