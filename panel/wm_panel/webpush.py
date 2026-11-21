"""Web Push without a third-party account: RFC 8291 payload encryption and an RFC 8292 VAPID JWT.

The keys are the panel's own (`WM_VAPID_*`, made once with any P-256 tool). The payload is
encrypted to the browser's subscription key, so a push service sees only timing and size.
Built on `cryptography` and `pyjwt`, both already present through `pyjwt[crypto]`.

Nothing here logs: the payload is notification text, and the keys are secrets.
"""
import base64
import hashlib
import hmac
import os
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# One record holds the whole message (RFC 8188 section 2): the payload, its delimiter octet and
# the 16-octet tag fit in it, and the panel's payloads are at most 3 KB.
RECORD_SIZE = 4096
# RFC 8292 section 2: a push service may refuse an `exp` more than 24 hours ahead.
VAPID_TTL_SECONDS = 12 * 3600


def b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def public_bytes(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962,
                            serialization.PublicFormat.UncompressedPoint)


def private_key(private_key_b64: str) -> ec.EllipticCurvePrivateKey:
    """The P-256 key from its base64url raw 32-octet scalar (`WM_VAPID_PRIVATE_KEY`)."""
    raw = b64url_decode(private_key_b64)
    if len(raw) != 32:
        raise ValueError("a P-256 private key is 32 octets")
    return ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())


def encrypt(payload: bytes, p256dh: str, auth: str, *, salt: bytes | None = None,
            server_key=None) -> bytes:
    """The `aes128gcm` body of one push message to the subscription `(p256dh, auth)`.

    `salt` and `server_key` (an `ec.EllipticCurvePrivateKey`) are fresh per message unless a
    test fixes them. Follows RFC 8291 section 3.4 step by step.
    """
    ua_public = b64url_decode(p256dh)
    auth_secret = b64url_decode(auth)
    if len(ua_public) != 65 or len(auth_secret) != 16:
        raise ValueError("a subscription key is a 65-octet point and a 16-octet secret")
    if len(payload) + 1 + 16 > RECORD_SIZE:
        raise ValueError("payload too large for one record")
    salt = os.urandom(16) if salt is None else salt
    server_key = ec.generate_private_key(ec.SECP256R1()) if server_key is None else server_key
    as_public = public_bytes(server_key.public_key())
    ua_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    ecdh_secret = server_key.exchange(ec.ECDH(), ua_key)

    prk_key = _hmac(auth_secret, ecdh_secret)
    ikm = _hmac(prk_key, b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]

    # The last (and only) record ends with the 0x02 delimiter and no padding.
    ciphertext = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    header = salt + RECORD_SIZE.to_bytes(4, "big") + bytes([len(as_public)]) + as_public
    return header + ciphertext


def audience(endpoint: str) -> str:
    """The endpoint's origin: scheme, host and a non-default port."""
    parts = urlsplit(endpoint)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("a push endpoint is an https URL")
    port = f":{parts.port}" if parts.port not in (None, 443) else ""
    return f"https://{parts.hostname}{port}"


def vapid_headers(endpoint: str, private_key_b64: str, public_key_b64: str, subject: str,
                  now: int) -> dict[str, str]:
    """The RFC 8292 `Authorization: vapid t=<JWT>, k=<public key>` for one endpoint."""
    claims = {"aud": audience(endpoint), "exp": now + VAPID_TTL_SECONDS, "sub": subject}
    token = jwt.encode(claims, private_key(private_key_b64), algorithm="ES256")
    return {"Authorization": f"vapid t={token}, k={public_key_b64}"}
