"""Sending sign-in codes through Resend (HTTP calls faked)."""

import io
import json
import logging
import urllib.error

import pytest

from app.services import email as email_service

# conftest's outbox fixture replaces send_login_code; keep the real one
real_send_login_code = email_service.send_login_code


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


@pytest.fixture
def resend(monkeypatch):
    """Switch to the Resend backend and record the requests sent to it."""
    monkeypatch.setattr(email_service.settings, "EMAIL_BACKEND", "resend")
    monkeypatch.setattr(email_service.settings, "RESEND_API_KEY", "re_test_key")
    monkeypatch.setattr(
        email_service.settings, "EMAIL_FROM", "Cracken <signin@example.com>"
    )
    requests = []

    def fake_urlopen(request, timeout):
        requests.append(request)
        return FakeResponse(json.dumps({"id": "email-123"}).encode())

    monkeypatch.setattr(email_service.urllib.request, "urlopen", fake_urlopen)
    return requests


def test_sends_code_through_resend(resend):
    real_send_login_code("a@example.com", "482913")

    [request] = resend
    assert request.full_url == "https://api.resend.com/emails"
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer re_test_key"
    assert request.get_header("User-agent") == "cracken-api"
    body = json.loads(request.data)
    assert body["from"] == "Cracken <signin@example.com>"
    assert body["to"] == ["a@example.com"]
    # Code in the subject and body, so iOS can autofill it
    assert body["subject"].startswith("482913 ")
    assert "482913" in body["text"]
    assert "482913" in body["html"]


def test_resend_refusal_raises_and_logs_reason(monkeypatch, caplog):
    monkeypatch.setattr(email_service.settings, "EMAIL_BACKEND", "resend")
    monkeypatch.setattr(email_service.settings, "RESEND_API_KEY", "re_bad")
    monkeypatch.setattr(email_service.settings, "EMAIL_FROM", "x@example.com")

    def refuse(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url,
            403,
            "Forbidden",
            {},
            io.BytesIO(b'{"message":"The example.com domain is not verified"}'),
        )

    monkeypatch.setattr(email_service.urllib.request, "urlopen", refuse)
    with caplog.at_level(logging.ERROR), pytest.raises(email_service.EmailSendError):
        real_send_login_code("a@example.com", "111222")
    assert "not verified" in caplog.text
    assert "111222" not in caplog.text


def test_resend_unreachable_raises(monkeypatch):
    monkeypatch.setattr(email_service.settings, "EMAIL_BACKEND", "resend")

    def unreachable(request, timeout):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(email_service.urllib.request, "urlopen", unreachable)
    with pytest.raises(email_service.EmailSendError):
        real_send_login_code("a@example.com", "111222")


def test_start_answers_503_when_email_fails(client, monkeypatch):
    def fail(email, code):
        raise email_service.EmailSendError("down")

    monkeypatch.setattr(email_service, "send_login_code", fail)
    response = client.post("/api/v1/auth/email/start", json={"email": "a@example.com"})
    assert response.status_code == 503
