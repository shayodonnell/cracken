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
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import bcrypt  # noqa: E402
import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from alembic import command  # noqa: E402
from app.core import clock  # noqa: E402
from app.database import engine, get_db  # noqa: E402
from app.main import app  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session", autouse=True)
def database_schema():
    """Build the schema once per run: wipe it, then run every migration."""
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    yield


@pytest.fixture(scope="session", autouse=True)
def fast_password_hashing():
    """
    Hash passwords with bcrypt's minimum cost (4) instead of the default (12).

    Every test registers and logs in users, and a full-cost hash takes about
    a quarter of a second, which made password hashing most of the test run.
    Only the cost changes; hashes are still real bcrypt and checked as usual.
    """
    real_gensalt = bcrypt.gensalt
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            bcrypt,
            "gensalt",
            lambda rounds=4, prefix=b"2b": real_gensalt(rounds, prefix),
        )
        yield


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


class Member:
    """A registered user, with headers for making requests as them."""

    def __init__(self, client: TestClient, name: str):
        email = f"{name.lower()}@example.com"
        password = "password123"
        response = client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "name": name,
                "password": password,
            },
        )
        assert response.status_code == 201, response.text
        token = client.post(
            "/api/v1/auth/login",
            data={
                "username": email,
                "password": password,
            },
        ).json()["access_token"]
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
