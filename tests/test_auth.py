"""Passwordless sign-in: email codes and Sign in with Apple."""

import hashlib
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.config import settings
from app.core import apple
from tests.conftest import sign_in

START = "/api/v1/auth/email/start"
VERIFY = "/api/v1/auth/email/verify"
APPLE = "/api/v1/auth/apple"
ME = "/api/v1/auth/me"
BUNDLE_ID = "com.example.cracken"


def me(client, token):
    return client.get(ME, headers={"Authorization": f"Bearer {token}"})


# --- Email codes ---


def test_email_code_creates_account_then_signs_in(client):
    first = sign_in(client, "Dana@Example.com", "Dana")
    assert first["is_new_user"] is True
    user = me(client, first["access_token"]).json()
    assert user["email"] == "dana@example.com"
    assert user["name"] == "Dana"

    second = sign_in(client, "dana@example.com")
    assert second["is_new_user"] is False
    assert me(client, second["access_token"]).json()["id"] == user["id"]


def test_name_defaults_to_email_name_part(client):
    token = sign_in(client, "erin@example.com")["access_token"]
    assert me(client, token).json()["name"] == "erin"


def test_start_does_not_reveal_whether_account_exists(client):
    sign_in(client, "dana@example.com")
    known = client.post(START, json={"email": "dana@example.com"})
    unknown = client.post(START, json={"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()


def test_wrong_code_rejected(client, outbox):
    client.post(START, json={"email": "dana@example.com"})
    wrong = "000000" if outbox["dana@example.com"] != "000000" else "111111"
    r = client.post(VERIFY, json={"email": "dana@example.com", "code": wrong})
    assert r.status_code == 400


def test_code_works_once(client, outbox):
    client.post(START, json={"email": "dana@example.com"})
    body = {"email": "dana@example.com", "code": outbox["dana@example.com"]}
    assert client.post(VERIFY, json=body).status_code == 200
    assert client.post(VERIFY, json=body).status_code == 400


def test_code_expires(client, outbox, set_now):
    set_now(datetime(2026, 1, 1, 9, 0))
    client.post(START, json={"email": "dana@example.com"})
    set_now(
        datetime(2026, 1, 1, 9, 0)
        + timedelta(minutes=settings.EMAIL_CODE_EXPIRE_MINUTES)
    )
    body = {"email": "dana@example.com", "code": outbox["dana@example.com"]}
    assert client.post(VERIFY, json=body).status_code == 400


def test_code_locked_after_too_many_wrong_guesses(client, outbox):
    client.post(START, json={"email": "dana@example.com"})
    code = outbox["dana@example.com"]
    wrong = f"{(int(code) + 1) % 1_000_000:06d}"
    for _ in range(settings.EMAIL_CODE_MAX_ATTEMPTS):
        r = client.post(VERIFY, json={"email": "dana@example.com", "code": wrong})
        assert r.status_code == 400
    r = client.post(VERIFY, json={"email": "dana@example.com", "code": code})
    assert r.status_code == 400


def test_new_code_replaces_old(client, outbox):
    client.post(START, json={"email": "dana@example.com"})
    old = outbox["dana@example.com"]
    client.post(START, json={"email": "dana@example.com"})
    new = outbox["dana@example.com"]
    if old != new:
        r = client.post(VERIFY, json={"email": "dana@example.com", "code": old})
        assert r.status_code == 400
    r = client.post(VERIFY, json={"email": "dana@example.com", "code": new})
    assert r.status_code == 200


def test_code_for_one_email_does_not_work_for_another(client, outbox):
    client.post(START, json={"email": "dana@example.com"})
    client.post(START, json={"email": "erin@example.com"})
    r = client.post(
        VERIFY, json={"email": "erin@example.com", "code": outbox["dana@example.com"]}
    )
    if outbox["dana@example.com"] != outbox["erin@example.com"]:
        assert r.status_code == 400


@pytest.mark.parametrize("code", ["12345", "1234567", "abcdef"])
def test_malformed_code_rejected(client, code):
    r = client.post(VERIFY, json={"email": "dana@example.com", "code": code})
    assert r.status_code == 422


def test_password_endpoints_are_gone(client):
    assert client.post("/api/v1/auth/register", json={}).status_code == 404
    assert client.post("/api/v1/auth/login", data={}).status_code == 404


def test_me_needs_a_token(client):
    assert client.get(ME).status_code == 401
    assert me(client, "not-a-token").status_code == 401


def test_edit_name(client):
    token = sign_in(client, "fay@example.com")["access_token"]
    auth = {"Authorization": f"Bearer {token}"}
    r = client.patch(ME, json={"name": "  Fay O'Neill  "}, headers=auth)
    assert r.status_code == 200
    assert r.json()["name"] == "Fay O'Neill"
    assert me(client, token).json()["name"] == "Fay O'Neill"


@pytest.mark.parametrize(
    "body", [{}, {"name": ""}, {"name": "   "}, {"name": "x" * 101}, {"name": None}]
)
def test_edit_name_rejects_bad_names(client, body):
    token = sign_in(client, "gus@example.com")["access_token"]
    r = client.patch(ME, json=body, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 422
    assert me(client, token).json()["name"] == "gus"


def test_edit_name_cannot_change_email(client):
    token = sign_in(client, "hal@example.com")["access_token"]
    r = client.patch(
        ME,
        json={"name": "Hal", "email": "other@example.com"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200
    assert r.json()["email"] == "hal@example.com"


def test_edit_name_needs_a_token(client):
    assert client.patch(ME, json={"name": "X"}).status_code == 401


# --- Sign in with Apple ---

_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def fake_apple(monkeypatch):
    """Trust our own test key as Apple's, and accept our bundle ID."""
    monkeypatch.setattr(apple, "get_signing_key", lambda token: _key.public_key())
    monkeypatch.setattr(settings, "APPLE_CLIENT_IDS", [BUNDLE_ID])


def apple_token(
    sub="001234.apple",
    email="dana@example.com",
    email_verified="true",
    nonce=None,
    aud=BUNDLE_ID,
    iss=apple.APPLE_ISSUER,
    key=_key,
    expires_in=600,
):
    now = datetime.now(UTC)
    claims = {
        "iss": iss,
        "aud": aud,
        "sub": sub,
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
    }
    if email is not None:
        claims["email"] = email
        claims["email_verified"] = email_verified
    if nonce is not None:
        claims["nonce"] = hashlib.sha256(nonce.encode()).hexdigest()
    return jwt.encode(claims, key, algorithm="RS256")


def test_apple_creates_account_then_signs_in(client):
    r = client.post(APPLE, json={"identity_token": apple_token(), "name": "Dana"})
    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] is True
    user = me(client, r.json()["access_token"]).json()
    assert (user["email"], user["name"]) == ("dana@example.com", "Dana")

    # Later sign-ins: no name, and the user may have changed their Apple email
    r = client.post(APPLE, json={"identity_token": apple_token(email="new@x.com")})
    assert r.json()["is_new_user"] is False
    assert me(client, r.json()["access_token"]).json()["id"] == user["id"]


def test_apple_links_to_existing_email_account(client):
    email_user = me(client, sign_in(client, "dana@example.com")["access_token"]).json()
    r = client.post(APPLE, json={"identity_token": apple_token()})
    assert r.json()["is_new_user"] is False
    assert me(client, r.json()["access_token"]).json()["id"] == email_user["id"]
    # And email sign-in still reaches the same account
    token = sign_in(client, "dana@example.com")["access_token"]
    assert me(client, token).json()["id"] == email_user["id"]


def test_apple_wont_link_unverified_email(client):
    sign_in(client, "dana@example.com")
    r = client.post(APPLE, json={"identity_token": apple_token(email_verified=False)})
    assert r.status_code == 400


def test_apple_email_already_linked_to_other_apple_id(client):
    client.post(APPLE, json={"identity_token": apple_token(sub="first")})
    r = client.post(APPLE, json={"identity_token": apple_token(sub="second")})
    assert r.status_code == 409


def test_apple_new_account_needs_email(client):
    r = client.post(APPLE, json={"identity_token": apple_token(email=None)})
    assert r.status_code == 400


def test_apple_nonce_checked(client):
    token = apple_token(nonce="raw-nonce")
    bad = client.post(APPLE, json={"identity_token": token, "nonce": "other"})
    assert bad.status_code == 401
    good = client.post(APPLE, json={"identity_token": token, "nonce": "raw-nonce"})
    assert good.status_code == 200


@pytest.mark.parametrize(
    "token_kwargs",
    [
        {"aud": "com.someone.else"},
        {"iss": "https://evil.example.com"},
        {"expires_in": -60},
        {"key": rsa.generate_private_key(public_exponent=65537, key_size=2048)},
    ],
    ids=["wrong-app", "wrong-issuer", "expired", "not-signed-by-apple"],
)
def test_apple_rejects_bad_tokens(client, token_kwargs):
    r = client.post(APPLE, json={"identity_token": apple_token(**token_kwargs)})
    assert r.status_code == 401


def test_apple_not_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "APPLE_CLIENT_IDS", [])
    r = client.post(APPLE, json={"identity_token": apple_token()})
    assert r.status_code == 401
