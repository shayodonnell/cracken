"""
Shared test setup.

Tests run against a real PostgreSQL database named by TEST_DATABASE_URL
(by default a `cracken_test` database on the docker-compose server).
It is kept separate from your dev database, because the schema is
rebuilt at the start of each test run.

Each test runs inside a transaction that is rolled back afterwards,
so tests don't see each other's data.
"""

import os

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://cracken_user:cracken_password@localhost:5432/cracken_test",
)
# Must be set before the app is imported, as settings are read at import time.
# Always overridden, so tests can never run against the dev database.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-bytes-long")

from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from alembic import command  # noqa: E402
from app.core import clock  # noqa: E402
from app.database import engine, get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import email as email_service  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session", autouse=True)
def database_schema():
    """Build the schema once per run: wipe it, then run every migration."""
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    yield


# Sign-in codes "emailed" during the current test, by address (latest wins)
sent_codes: dict[str, str] = {}


@pytest.fixture(autouse=True)
def outbox(monkeypatch):
    """Capture sign-in codes instead of sending them: outbox["a@b.com"] -> code."""
    sent_codes.clear()
    monkeypatch.setattr(
        email_service, "send_login_code", lambda e, c: sent_codes.__setitem__(e, c)
    )
    return sent_codes


@pytest.fixture
def db():
    """A session whose changes are all rolled back after the test."""
    connection = engine.connect()
    transaction = connection.begin()
    # Commits inside the app become savepoints, so the outer rollback undoes them
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def client(db):
    """API client that uses the test session."""
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def set_now(monkeypatch):
    """Freeze the app's clock: set_now(datetime(2026, 1, 1, 9, 0))."""

    def _set(when: datetime):
        monkeypatch.setattr(clock, "utcnow", lambda: when)

    return _set


def sign_in(client: TestClient, email: str, name: str | None = None) -> dict:
    """Sign in with an email code; returns the token response."""
    response = client.post("/api/v1/auth/email/start", json={"email": email})
    assert response.status_code == 202, response.text
    body = {"email": email, "code": sent_codes[email.lower()]}
    if name:
        body["name"] = name
    response = client.post("/api/v1/auth/email/verify", json=body)
    assert response.status_code == 200, response.text
    return response.json()


class Member:
    """A signed-up user, with headers for making requests as them."""

    def __init__(self, client: TestClient, name: str):
        token = sign_in(client, f"{name.lower()}@example.com", name)["access_token"]
        self.headers = {"Authorization": f"Bearer {token}"}
        self.id = client.get("/api/v1/auth/me", headers=self.headers).json()["id"]
        self.name = name


@pytest.fixture
def house(client):
    """
    A group with three members: Alice (admin), Bob and Carol.

    Returns a namespace with alice, bob, carol, group_id and tasks_url.
    """
    alice, bob, carol = (Member(client, n) for n in ("Alice", "Bob", "Carol"))
    group = client.post(
        "/api/v1/groups", json={"name": "House"}, headers=alice.headers
    ).json()
    for member in (bob, carol):
        response = client.post(
            "/api/v1/groups/join",
            json={"invite_code": group["invite_code"]},
            headers=member.headers,
        )
        assert response.status_code in (200, 201), response.text

    class House:
        pass

    h = House()
    h.alice, h.bob, h.carol = alice, bob, carol
    h.group_id = group["id"]
    h.tasks_url = f"/api/v1/groups/{group['id']}/tasks"
    h.completions_url = f"/api/v1/groups/{group['id']}/completions"
    return h
