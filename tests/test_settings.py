"""Production settings: CORS origins, debug, API docs and the SECRET_KEY check."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.config import EXAMPLE_SECRET_KEY, Settings
from app.main import build_app

# What production needs to start (a real email backend)
PRODUCTION = {
    "ENVIRONMENT": "production",
    "EMAIL_BACKEND": "resend",
    "RESEND_API_KEY": "re_test",
    "EMAIL_FROM": "Cracken <signin@example.com>",
}


def make_settings(**overrides) -> Settings:
    """Settings from these values only, ignoring any .env file."""
    values = {"DATABASE_URL": "postgresql+psycopg://x@localhost/x", "SECRET_KEY": "k"}
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_cors_origins_read_from_comma_separated_string(monkeypatch):
    monkeypatch.setenv(
        "CORS_ORIGINS", "https://app.example.com, http://localhost:3000/"
    )
    settings = make_settings()
    assert settings.CORS_ORIGINS == ["https://app.example.com", "http://localhost:3000"]


def test_cors_origins_default_to_none_allowed(monkeypatch):
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert make_settings().CORS_ORIGINS == []


def test_allowed_origin_gets_cors_headers():
    app = build_app(make_settings(CORS_ORIGINS="https://app.example.com"))
    client = TestClient(app)
    response = client.options(
        "/anything",
        headers={
            "Origin": "https://app.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://app.example.com"


def test_other_origin_is_refused():
    app = build_app(make_settings(CORS_ORIGINS="https://app.example.com"))
    client = TestClient(app)
    response = client.options(
        "/anything",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert "access-control-allow-origin" not in response.headers


def test_example_secret_key_is_refused():
    with pytest.raises(ValidationError, match="example value"):
        make_settings(SECRET_KEY=EXAMPLE_SECRET_KEY)


def test_debug_is_refused_in_production():
    with pytest.raises(ValidationError, match="DEBUG"):
        make_settings(**PRODUCTION, DEBUG=True)


def test_wildcard_origin_is_refused_in_production():
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        make_settings(**PRODUCTION, CORS_ORIGINS="*")


def test_docs_on_in_development_by_default():
    client = TestClient(build_app(make_settings()))
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_docs_off_in_production_by_default():
    client = TestClient(build_app(make_settings(**PRODUCTION)))
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_docs_can_be_turned_on_in_production():
    settings = make_settings(**PRODUCTION, DOCS_ENABLED=True)
    client = TestClient(build_app(settings))
    assert client.get("/docs").status_code == 200


def test_console_email_is_refused_in_production():
    with pytest.raises(ValidationError, match="EMAIL_BACKEND"):
        make_settings(**{**PRODUCTION, "EMAIL_BACKEND": "console"})


@pytest.mark.parametrize("missing", ["RESEND_API_KEY", "EMAIL_FROM"])
def test_resend_needs_key_and_from_address(missing):
    values = {**PRODUCTION, missing: None}
    with pytest.raises(ValidationError, match=missing):
        make_settings(**values)


def test_fly_postgres_urls_use_psycopg_driver():
    settings = make_settings(
        DATABASE_URL="postgres://u:p@pooler.example:5432/db",
        DIRECT_DATABASE_URL="postgresql://u:p@direct.example:5432/db",
    )
    assert settings.DATABASE_URL == "postgresql+psycopg://u:p@pooler.example:5432/db"
    assert settings.migration_database_url == (
        "postgresql+psycopg://u:p@direct.example:5432/db"
    )


def test_migrations_fall_back_to_database_url():
    settings = make_settings(DATABASE_URL="postgresql+psycopg://u:p@db.example/db")
    assert settings.migration_database_url == "postgresql+psycopg://u:p@db.example/db"
