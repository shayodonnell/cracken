"""Deleting your account."""

from datetime import timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)
from sqlalchemy import select

from app.config import settings
from app.core import apple
from app.models.email_login_code import EmailLoginCode
from app.models.group import Group, group_members
from app.models.user import User
from tests.conftest import Member, sign_in
from tests.test_auth import APPLE, BUNDLE_ID, apple_token
from tests.test_leaving import rotation
from tests.test_nudges import my_nudges, nudge
from tests.test_swaps import TUESDAY, debts, turn, weekly
from tests.test_turns import log

ME = "/api/v1/auth/me"


def delete_account(client, member, **body):
    response = client.request("DELETE", ME, json=body or None, headers=member.headers)
    assert response.status_code == 204, response.text


def members(db, house):
    """Who is in the house now, and their roles."""
    rows = db.execute(
        select(group_members.c.user_id, group_members.c.role).where(
            group_members.c.group_id == house.group_id
        )
    )
    return dict(rows.all())


def logbook(client, house, as_member):
    response = client.get(house.completions_url, headers=as_member.headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_deleted_account_is_gone(client, house, db):
    delete_account(client, house.bob)

    assert client.get(ME, headers=house.bob.headers).status_code == 401
    assert db.get(User, house.bob.id) is None


def test_needs_a_token(client):
    assert client.delete(ME).status_code == 401


def test_signing_in_again_makes_a_new_account(client, house):
    delete_account(client, house.bob)
    again = sign_in(client, "bob@example.com")
    assert again["is_new_user"] is True


def test_leaves_groups_and_rotations(client, house, db, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, b, c])
    log(client, house, task["id"], house.alice)
    assert turn(client, house, task["id"]) == [b]

    delete_account(client, house.bob)

    assert members(db, house) == {a: "admin", c: "member"}
    assert rotation(client, house, task["id"]) == [a, c]
    # Bob's open turn passes on
    assert turn(client, house, task["id"]) == [c]


def test_admin_passes_to_oldest_member(client, house, db):
    delete_account(client, house.alice)

    assert members(db, house) == {
        house.bob.id: "admin",
        house.carol.id: "member",
    }
    assert db.get(Group, house.group_id).created_by == house.bob.id


def test_group_with_no_one_left_is_deleted(client, db):
    solo = Member(client, "Solo")
    group = client.post(
        "/api/v1/groups", json={"name": "Flat"}, headers=solo.headers
    ).json()

    delete_account(client, solo)

    assert db.get(Group, group["id"]) is None


def test_logbook_keeps_history_without_them(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [b, c])
    # Bob logs his own turn; Alice logs Carol's turn as done by Bob and Carol
    log(client, house, task["id"], house.bob)
    log(client, house, task["id"], house.alice, done_by_ids=[b, c])

    delete_account(client, house.bob)

    entries = logbook(client, house, house.alice)
    assert len(entries) == 2
    by_bob = next(e for e in entries if e["logged_by"] is None)
    assert by_bob["done_by"] == [] and by_bob["responsible"] == []
    by_alice = next(e for e in entries if e["logged_by"] is not None)
    assert by_alice["logged_by"]["id"] == a
    assert [u["id"] for u in by_alice["done_by"]] == [c]


def test_owed_turns_and_nudges_go(client, house, set_now):
    a, b, c = house.alice.id, house.bob.id, house.carol.id
    set_now(TUESDAY - timedelta(days=1))
    task = weekly(client, house, [a, b, c])
    # Carol covers Alice: Alice owes Carol
    log(client, house, task["id"], house.carol, done_by_ids=[c])
    assert debts(client, house, task["id"]) == [(a, c)]
    # Bob is on turn; Carol nudges him, and Bob nudges nobody
    assert nudge(client, house, task["id"], house.carol).status_code == 201

    delete_account(client, house.carol)

    assert debts(client, house, task["id"]) == []
    assert my_nudges(client, house, house.bob) == []


def test_pending_sign_in_code_is_deleted(client, house, db):
    client.post("/api/v1/auth/email/start", json={"email": "bob@example.com"})

    delete_account(client, house.bob)

    assert db.query(EmailLoginCode).filter_by(email="bob@example.com").count() == 0


# --- Sign in with Apple ---

_ec_key = ec.generate_private_key(ec.SECP256R1())
_ec_pem = _ec_key.private_bytes(
    Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
).decode()


@pytest.fixture
def apple_member(client, monkeypatch):
    """Dana, signed in with Apple, with the Apple key configured."""
    from tests.test_auth import _key

    monkeypatch.setattr(apple, "get_signing_key", lambda token: _key.public_key())
    monkeypatch.setattr(settings, "APPLE_CLIENT_IDS", [BUNDLE_ID])
    monkeypatch.setattr(settings, "APPLE_TEAM_ID", "TEAM123")
    monkeypatch.setattr(settings, "APPLE_KEY_ID", "KEY123")
    monkeypatch.setattr(settings, "APPLE_PRIVATE_KEY", _ec_pem)
    token = client.post(APPLE, json={"identity_token": apple_token()}).json()

    class Dana:
        headers = {"Authorization": f"Bearer {token['access_token']}"}

    return Dana


@pytest.fixture
def apple_calls(monkeypatch):
    """Record calls to Apple instead of making them."""
    calls = []

    def fake_post(url, data):
        calls.append((url, data))
        if url == apple.APPLE_TOKEN_URL:
            return {"refresh_token": "refresh-123", "access_token": "x"}
        return {}

    monkeypatch.setattr(apple, "post_form", fake_post)
    return calls


def test_apple_sign_in_is_revoked(client, apple_member, apple_calls):
    delete_account(client, apple_member, apple_authorization_code="code-abc")

    (token_url, token_data), (revoke_url, revoke_data) = apple_calls
    assert token_url == apple.APPLE_TOKEN_URL
    assert token_data["code"] == "code-abc"
    assert token_data["grant_type"] == "authorization_code"
    assert token_data["client_id"] == BUNDLE_ID
    assert revoke_url == apple.APPLE_REVOKE_URL
    assert revoke_data["token"] == "refresh-123"
    assert revoke_data["token_type_hint"] == "refresh_token"

    secret = revoke_data["client_secret"]
    claims = apple.jwt.decode(
        secret,
        _ec_key.public_key(),
        algorithms=["ES256"],
        audience=apple.APPLE_ISSUER,
    )
    assert claims["iss"] == "TEAM123" and claims["sub"] == BUNDLE_ID
    assert apple.jwt.get_unverified_header(secret)["kid"] == "KEY123"


def test_account_deleted_even_if_apple_revoke_fails(client, apple_member, monkeypatch):
    def failing_post(url, data):
        raise apple.AppleRevokeError("Apple is down")

    monkeypatch.setattr(apple, "post_form", failing_post)

    delete_account(client, apple_member, apple_authorization_code="code-abc")

    assert client.get(ME, headers=apple_member.headers).status_code == 401


def test_apple_account_without_code_is_still_deleted(client, apple_member, apple_calls):
    delete_account(client, apple_member)

    assert apple_calls == []
    assert client.get(ME, headers=apple_member.headers).status_code == 401


def test_email_account_never_calls_apple(client, house, apple_calls):
    delete_account(client, house.bob, apple_authorization_code="code-abc")
    assert apple_calls == []


def test_private_key_newlines_unescaped():
    from app.config import Settings

    escaped = _ec_pem.replace("\n", "\\n")
    s = Settings(
        DATABASE_URL="postgresql://x", SECRET_KEY="k" * 32, APPLE_PRIVATE_KEY=escaped
    )
    assert s.APPLE_PRIVATE_KEY == _ec_pem


def test_refresh_tokens_stop_working(client):
    tokens = sign_in(client, "erin@example.com")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert client.delete(ME, headers=headers).status_code == 204

    r = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert r.status_code == 401
