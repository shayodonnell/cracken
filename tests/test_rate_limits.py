"""Rate limits on sign-in, join-group and nudge endpoints (429 when over)."""

from datetime import datetime, timedelta

import pytest

from app.config import settings
from app.core import rate_limit
from app.models.rate_limit import RateLimitBucket

START = "/api/v1/auth/email/start"
VERIFY = "/api/v1/auth/email/verify"
APPLE = "/api/v1/auth/apple"
JOIN = "/api/v1/groups/join"
NOW = datetime(2026, 1, 1, 9, 0)


@pytest.fixture(autouse=True)
def frozen(set_now):
    set_now(NOW)


def start(client, email):
    return client.post(START, json={"email": email})


def assert_limited(response):
    assert response.status_code == 429, response.text
    assert int(response.headers["Retry-After"]) > 0


def test_email_start_limited_per_email(client, set_now):
    limit = rate_limit.EMAIL_START_PER_EMAIL
    for _ in range(limit.limit):
        assert start(client, "a@example.com").status_code == 202
    response = start(client, "A@example.com")  # same address, any case
    assert_limited(response)
    assert int(response.headers["Retry-After"]) == limit.window.total_seconds()

    # Other addresses are unaffected
    assert start(client, "b@example.com").status_code == 202

    # A new window starts once this one ends
    set_now(NOW + limit.window)
    assert start(client, "a@example.com").status_code == 202


def test_limited_requests_send_no_code(client, outbox):
    for _ in range(rate_limit.EMAIL_START_PER_EMAIL.limit):
        start(client, "a@example.com")
    outbox.clear()
    assert_limited(start(client, "a@example.com"))
    assert outbox == {}


def test_email_start_limited_per_ip(client):
    for i in range(rate_limit.EMAIL_START_PER_IP.limit):
        assert start(client, f"user{i}@example.com").status_code == 202
    assert_limited(start(client, "fresh@example.com"))


def test_email_verify_limited_per_ip(client):
    start(client, "a@example.com")
    wrong = {"email": "a@example.com", "code": "000000"}
    for _ in range(rate_limit.EMAIL_VERIFY_PER_IP.limit):
        assert client.post(VERIFY, json=wrong).status_code in (200, 400)
    assert_limited(client.post(VERIFY, json=wrong))


def test_apple_limited_per_ip(client):
    body = {"identity_token": "not-a-token"}
    for _ in range(rate_limit.APPLE_PER_IP.limit):
        assert client.post(APPLE, json=body).status_code == 401
    assert_limited(client.post(APPLE, json=body))


def test_refresh_limited_per_ip(client):
    body = {"refresh_token": "not-a-token"}
    for _ in range(rate_limit.REFRESH_PER_IP.limit):
        assert client.post("/api/v1/auth/refresh", json=body).status_code == 401
    assert_limited(client.post("/api/v1/auth/refresh", json=body))


def test_join_group_limited_per_user(client, house):
    bad = {"invite_code": "NOPE1234"}
    for _ in range(rate_limit.JOIN_GROUP_PER_USER.limit - 1):  # house used one
        assert client.post(JOIN, json=bad, headers=house.bob.headers).status_code == 404
    assert_limited(client.post(JOIN, json=bad, headers=house.bob.headers))

    # Per user: Carol has her own allowance
    response = client.post(JOIN, json=bad, headers=house.carol.headers)
    assert response.status_code == 404


def test_nudge_limited_per_user(client, house):
    url = f"{house.tasks_url}/999999/nudge"
    for _ in range(rate_limit.NUDGE_PER_USER.limit):
        assert client.post(url, headers=house.bob.headers).status_code == 404
    assert_limited(client.post(url, headers=house.bob.headers))
    assert client.post(url, headers=house.carol.headers).status_code == 404


def test_can_be_turned_off(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    for _ in range(rate_limit.EMAIL_START_PER_EMAIL.limit + 1):
        assert start(client, "a@example.com").status_code == 202


def test_expired_buckets_are_pruned(client, db, set_now, monkeypatch):
    start(client, "old@example.com")
    set_now(NOW + timedelta(days=1))
    monkeypatch.setattr(rate_limit, "PRUNE_CHANCE", 1)
    start(client, "new@example.com")
    keys = {b.key for b in db.query(RateLimitBucket)}
    assert not any("old@example.com" in k for k in keys)
    assert any("new@example.com" in k for k in keys)


def test_client_ip_read_from_proxy_header(client, monkeypatch):
    monkeypatch.setattr(settings, "CLIENT_IP_HEADER", "Fly-Client-IP")
    limit = rate_limit.EMAIL_START_PER_IP.limit

    def start_from(ip, email):
        return client.post(START, json={"email": email}, headers={"Fly-Client-IP": ip})

    for i in range(limit):
        assert start_from("203.0.113.1", f"user{i}@example.com").status_code == 202
    assert_limited(start_from("203.0.113.1", "fresh@example.com"))
    # Another client behind the same proxy has its own count
    assert start_from("203.0.113.2", "other@example.com").status_code == 202
