"""Request IDs, JSON logs, the 500 for unhandled errors, and Sentry reporting."""

import io
import json
import logging

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from sentry_sdk.transport import Transport

from app.config import Settings
from app.core import observability
from app.core.observability import JsonFormatter, RequestIdFilter
from app.main import build_app
from app.services import email as email_service

# The real function: conftest swaps the module attribute out during each test
real_send_login_code = email_service.send_login_code


# What production needs to start (a real email backend)
PRODUCTION = {
    "ENVIRONMENT": "production",
    "EMAIL_BACKEND": "resend",
    "RESEND_API_KEY": "re_test",
    "EMAIL_FROM": "Cracken <signin@example.com>",
}


def make_settings(**overrides) -> Settings:
    values = {"DATABASE_URL": "postgresql+psycopg://x@localhost/x", "SECRET_KEY": "k"}
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def json_log():
    """Collect JSON lines, as the app writes them, from every logger."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(RequestIdFilter())
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    root.removeHandler(handler)
    root.setLevel(old_level)


def crashing_app():
    app = build_app(make_settings())

    @app.post("/boom")
    def boom():
        raise RuntimeError("kaboom")

    @app.get("/log")
    def log_something():
        logging.getLogger("cracken.test").info("inside", extra={"group_id": 7})
        return {}

    return app


def test_response_carries_a_new_request_id():
    response = TestClient(crashing_app()).get("/log")
    assert len(response.headers["X-Request-ID"]) == 32


def test_safe_incoming_request_id_is_kept():
    response = TestClient(crashing_app()).get(
        "/log", headers={"X-Request-ID": "abc-123.x_y"}
    )
    assert response.headers["X-Request-ID"] == "abc-123.x_y"


@pytest.mark.parametrize("bad", ["has space", "a" * 65, "line\\nbreak", "{json}"])
def test_unsafe_incoming_request_id_is_replaced(bad):
    response = TestClient(crashing_app()).get("/log", headers={"X-Request-ID": bad})
    assert response.headers["X-Request-ID"] != bad


def test_log_lines_are_json_with_the_request_id(json_log):
    response = TestClient(crashing_app()).get(
        "/log?token=secret", headers={"X-Request-ID": "req-1"}
    )
    lines = json_log()
    inside = next(line for line in lines if line["message"] == "inside")
    assert inside["request_id"] == "req-1"
    assert inside["level"] == "INFO"
    assert inside["logger"] == "cracken.test"
    assert inside["group_id"] == 7
    assert "time" in inside

    access = next(line for line in lines if line["logger"] == "cracken.request")
    assert access["request_id"] == response.headers["X-Request-ID"]
    assert access["method"] == "GET"
    assert access["path"] == "/log"
    assert access["status"] == 200
    assert isinstance(access["duration_ms"], float)
    # Query strings can hold secrets, so the app never logs them
    app_lines = [line for line in lines if line["logger"].startswith("cracken")]
    assert "secret" not in json.dumps(app_lines)


def test_unhandled_error_is_a_500_naming_the_request_id(json_log):
    client = TestClient(crashing_app(), raise_server_exceptions=False)
    response = client.post("/boom", headers={"X-Request-ID": "req-2"})

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error", "request_id": "req-2"}
    assert response.headers["X-Request-ID"] == "req-2"

    error = next(line for line in json_log() if line["level"] == "ERROR")
    assert error["request_id"] == "req-2"
    assert "RuntimeError: kaboom" in error["exception"]
    access = [line for line in json_log() if line["message"] == "POST /boom 500"]
    assert len(access) == 1


def test_log_format_defaults_to_json_in_production_only():
    assert make_settings().log_format == "text"
    assert make_settings(**PRODUCTION).log_format == "json"
    assert make_settings(LOG_FORMAT="json").log_format == "json"


def test_no_sentry_without_dsn(monkeypatch):
    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: pytest.fail("init called"))
    assert observability.init_error_tracking(make_settings()) is False


class CapturingTransport(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.events = []

    def capture_envelope(self, envelope):
        for item in envelope.items:
            if item.type == "event":
                self.events.append(item.payload.json)


@pytest.fixture
def sentry_events(monkeypatch):
    """Start Sentry for real, but keep its events here instead of sending them."""
    transport = CapturingTransport()
    real_init = sentry_sdk.init
    monkeypatch.setattr(
        sentry_sdk, "init", lambda **kw: real_init(transport=transport, **kw)
    )
    yield transport.events
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


def test_unhandled_error_reaches_sentry_without_the_request_body(sentry_events):
    settings = make_settings(SENTRY_DSN="https://key@o0.ingest.sentry.io/0")
    assert observability.init_error_tracking(settings) is True

    client = TestClient(crashing_app(), raise_server_exceptions=False)
    response = client.post("/boom", json={"code": "123456"})
    sentry_sdk.flush()

    assert response.status_code == 500
    assert len(sentry_events) >= 1
    event = sentry_events[0]
    assert event["exception"]["values"][-1]["value"] == "kaboom"
    assert event["environment"] == "development"
    assert "123456" not in json.dumps(event)


def test_production_never_logs_the_sign_in_code(monkeypatch, caplog):
    monkeypatch.setattr(email_service.settings, "ENVIRONMENT", "production")
    with caplog.at_level(logging.DEBUG):
        real_send_login_code("a@example.com", "987654")
    assert caplog.records
    assert "987654" not in caplog.text
