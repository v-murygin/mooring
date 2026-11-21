"""RFC 8291 encryption against the RFC's own example, and the RFC 8292 VAPID JWT."""
import hashlib
import hmac

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from wm_panel import webpush
from wm_panel.webpush import b64url_decode, b64url_encode

# RFC 8291 section 5 and appendix A, whitespace removed.
PLAINTEXT = b"When I grow up, I want to be a watermelon"
AS_PRIVATE = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
AS_PUBLIC = ("BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIg"
             "Dll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8")
UA_PRIVATE = "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"
UA_PUBLIC = ("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcx"
             "aOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4")
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
BODY = ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
        "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
        "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def _decrypt(body: bytes, ua_private_b64: str, auth_b64: str) -> bytes:
    """The user agent's side of RFC 8291 section 3.4, written independently of `encrypt`."""
    salt, rs, idlen = body[:16], int.from_bytes(body[16:20], "big"), body[20]
    as_public = body[21:21 + idlen]
    assert rs == 4096 and idlen == 65
    ua_key = webpush.private_key(ua_private_b64)
    ua_public = webpush.public_bytes(ua_key.public_key())
    secret = ua_key.exchange(
        ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
    def mac(k, d):
        return hmac.new(k, d, hashlib.sha256).digest()
    ikm = mac(mac(b64url_decode(auth_b64), secret),
              b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = mac(salt, ikm)
    cek = mac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = mac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    record = AESGCM(cek).decrypt(nonce, body[21 + idlen:], None)
    assert record.endswith(b"\x02")
    return record[:-1]


def test_rfc8291_vector():
    body = webpush.encrypt(PLAINTEXT, UA_PUBLIC, AUTH, salt=b64url_decode(SALT),
                           server_key=webpush.private_key(AS_PRIVATE))
    assert b64url_encode(body) == BODY
    # The 86-octet header, 41 octets plus the delimiter, and the 16-octet tag. (The example's
    # `Content-Length: 145` is one more than its own body.)
    assert len(body) == 86 + 42 + 16
    assert _decrypt(body, UA_PRIVATE, AUTH) == PLAINTEXT


def test_encrypt_is_fresh_per_message_and_round_trips():
    first = webpush.encrypt(PLAINTEXT, UA_PUBLIC, AUTH)
    second = webpush.encrypt(PLAINTEXT, UA_PUBLIC, AUTH)
    assert first[:16] != second[:16] and first[21:86] != second[21:86]   # salt and key
    assert _decrypt(first, UA_PRIVATE, AUTH) == PLAINTEXT


def test_encrypt_refuses_a_bad_key_or_an_oversized_payload():
    with pytest.raises(ValueError):
        webpush.encrypt(b"x", UA_PUBLIC[:-4], AUTH)
    with pytest.raises(ValueError):
        webpush.encrypt(b"x" * 4096, UA_PUBLIC, AUTH)


def test_vapid_jwt_verifies_and_aud_is_origin():
    now = 1_700_000_000
    headers = webpush.vapid_headers("https://push.example/abc", AS_PRIVATE, AS_PUBLIC,
                                    "https://agents.example", now)
    scheme, _, params = headers["Authorization"].partition(" ")
    assert scheme == "vapid"
    fields = dict(p.strip().split("=", 1) for p in params.split(","))
    assert fields["k"] == AS_PUBLIC
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64url_decode(AS_PUBLIC))
    claims = jwt.decode(fields["t"], public, algorithms=["ES256"], audience="https://push.example",
                        options={"verify_exp": False})
    assert jwt.get_unverified_header(fields["t"]) == {"alg": "ES256", "typ": "JWT"}
    assert claims["aud"] == "https://push.example"
    assert claims["sub"] == "https://agents.example"
    assert now < claims["exp"] <= now + 12 * 3600


def test_audience_keeps_a_non_default_port_and_refuses_http():
    assert webpush.audience("https://push.example:8443/x?y") == "https://push.example:8443"
    assert webpush.audience("https://push.example:443/x") == "https://push.example"
    with pytest.raises(ValueError):
        webpush.audience("http://push.example/x")
