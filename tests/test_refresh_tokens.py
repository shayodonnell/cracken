"""Refresh tokens: issued at sign-in, rotated by /refresh, revoked by /logout."""

from datetime import datetime, timedelta

from app.config import settings
from app.models.refresh_token import RefreshToken
from tests.conftest import sign_in

REFRESH = "/api/v1/auth/refresh"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/auth/me"


def refresh(client, token):
    return client.post(REFRESH, json={"refresh_token": token})


def me(client, access_token):
    return client.get(ME, headers={"Authorization": f"Bearer {access_token}"})


def test_sign_in_returns_access_and_refresh_tokens(client):
    tokens = sign_in(client, "dana@example.com")
    assert tokens["access_token"]
    assert tokens["refresh_token"]
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] == settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60


def test_refresh_token_is_stored_hashed(client, db):
    tokens = sign_in(client, "dana@example.com")
    stored = db.query(RefreshToken).one()
    assert stored.token_hash != tokens["refresh_token"]
    assert tokens["refresh_token"] not in stored.token_hash


def test_refresh_returns_new_tokens(client):
    first = sign_in(client, "dana@example.com")
    r = refresh(client, first["refresh_token"])
    assert r.status_code == 200, r.text
    second = r.json()
    assert second["refresh_token"] != first["refresh_token"]
    assert second["is_new_user"] is False
    user = me(client, second["access_token"]).json()
    assert user["email"] == "dana@example.com"


def test_refresh_rotates_old_token_stops_working(client):
    first = sign_in(client, "dana@example.com")["refresh_token"]
    assert refresh(client, first).status_code == 200
    assert refresh(client, first).status_code == 401


def test_reusing_old_token_revokes_whole_sign_in(client):
    first = sign_in(client, "dana@example.com")["refresh_token"]
    second = refresh(client, first).json()["refresh_token"]
    # Someone replays the old token: the newer one dies too
    assert refresh(client, first).status_code == 401
    assert refresh(client, second).status_code == 401


def test_reuse_only_revokes_that_device(client):
    phone = sign_in(client, "dana@example.com")["refresh_token"]
    ipad = sign_in(client, "dana@example.com")["refresh_token"]
    refresh(client, phone)
    refresh(client, phone)  # reuse
    assert refresh(client, ipad).status_code == 200


def test_unknown_refresh_token_rejected(client):
    r = refresh(client, "not-a-real-token")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


def test_access_token_is_not_a_refresh_token(client):
    access = sign_in(client, "dana@example.com")["access_token"]
    assert refresh(client, access).status_code == 401


def test_refresh_token_expires(client, set_now):
    start = datetime(2026, 1, 1, 9, 0)
    set_now(start)
    token = sign_in(client, "dana@example.com")["refresh_token"]
    set_now(start + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS))
    assert refresh(client, token).status_code == 401


def test_refreshing_extends_expiry(client, set_now):
    start = datetime(2026, 1, 1, 9, 0)
    days = settings.REFRESH_TOKEN_EXPIRE_DAYS
    set_now(start)
    token = sign_in(client, "dana@example.com")["refresh_token"]
    set_now(start + timedelta(days=days - 1))
    token = refresh(client, token).json()["refresh_token"]
    set_now(start + timedelta(days=days + 1))
    assert refresh(client, token).status_code == 200


def test_expired_tokens_are_tidied_up(client, db, set_now):
    start = datetime(2026, 1, 1, 9, 0)
    set_now(start)
    sign_in(client, "dana@example.com")
    set_now(start + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS + 1))
    sign_in(client, "dana@example.com")
    assert db.query(RefreshToken).count() == 1


def test_logout_revokes_refresh_token(client):
    token = sign_in(client, "dana@example.com")["refresh_token"]
    r = client.post(LOGOUT, json={"refresh_token": token})
    assert r.status_code == 204
    assert refresh(client, token).status_code == 401


def test_logout_with_rotated_token_revokes_current_one(client):
    first = sign_in(client, "dana@example.com")["refresh_token"]
    second = refresh(client, first).json()["refresh_token"]
    client.post(LOGOUT, json={"refresh_token": first})
    assert refresh(client, second).status_code == 401


def test_logout_leaves_other_devices_signed_in(client):
    phone = sign_in(client, "dana@example.com")["refresh_token"]
    ipad = sign_in(client, "dana@example.com")["refresh_token"]
    client.post(LOGOUT, json={"refresh_token": phone})
    assert refresh(client, ipad).status_code == 200


def test_logout_is_idempotent(client):
    token = sign_in(client, "dana@example.com")["refresh_token"]
    assert client.post(LOGOUT, json={"refresh_token": token}).status_code == 204
    assert client.post(LOGOUT, json={"refresh_token": token}).status_code == 204
    r = client.post(LOGOUT, json={"refresh_token": "unknown"})
    assert r.status_code == 204


def test_refresh_needs_a_token(client):
    assert client.post(REFRESH, json={}).status_code == 422
    assert client.post(REFRESH, json={"refresh_token": ""}).status_code == 422
