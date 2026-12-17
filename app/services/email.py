"""Sending email: sign-in codes.

EMAIL_BACKEND picks how:
- "console" logs codes instead of sending them (development and tests).
  Production refuses to start with it (see app/config.py).
- "resend" sends through Resend's HTTP API (https://resend.com), using
  RESEND_API_KEY and EMAIL_FROM.
"""

import json
import logging
import urllib.error
import urllib.request

from app.config import settings

logger = logging.getLogger("cracken.email")

RESEND_URL = "https://api.resend.com/emails"
RESEND_TIMEOUT_SECONDS = 10


class EmailSendError(Exception):
    """The email provider didn't accept the email."""


def login_code_message(code: str) -> tuple[str, str, str]:
    """Subject, plain text and HTML for a sign-in code email.

    The code is at the start of the subject and in the body so iOS can offer
    it above the keyboard (Mail's one-time code autofill).
    """
    minutes = settings.EMAIL_CODE_EXPIRE_MINUTES
    subject = f"{code} is your Cracken sign-in code"
    text = (
        f"Your Cracken sign-in code is {code}\n\n"
        f"It works for {minutes} minutes. If you didn't ask for it, "
        "you can ignore this email."
    )
    html = (
        f"<p>Your Cracken sign-in code is</p>"
        f'<p style="font-size:28px;font-weight:bold;letter-spacing:4px">{code}</p>'
        f"<p>It works for {minutes} minutes. If you didn't ask for it, "
        "you can ignore this email.</p>"
    )
    return subject, text, html


def send_login_code(email: str, code: str) -> None:
    """Send a sign-in code to an email address.

    Raises EmailSendError if the provider refuses or can't be reached.
    """
    if settings.EMAIL_BACKEND == "console":
        if settings.ENVIRONMENT == "production":
            logger.error("No email provider set up: sign-in code not sent")
        else:
            logger.warning("Sign-in code for %s: %s", email, code)
        return
    if settings.EMAIL_BACKEND == "resend":
        subject, text, html = login_code_message(code)
        _send_with_resend(email, subject, text, html)
        return
    raise RuntimeError(f"Unknown EMAIL_BACKEND {settings.EMAIL_BACKEND!r}")


def _send_with_resend(to: str, subject: str, text: str, html: str) -> None:
    body = json.dumps(
        {
            "from": settings.EMAIL_FROM,
            "to": [to],
            "subject": subject,
            "text": text,
            "html": html,
        }
    ).encode()
    request = urllib.request.Request(
        RESEND_URL,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {settings.RESEND_API_KEY}",
            "Content-Type": "application/json",
            # Resend rejects requests without a User-Agent
            "User-Agent": "cracken-api",
        },
    )
    try:
        with urllib.request.urlopen(
            request, timeout=RESEND_TIMEOUT_SECONDS
        ) as response:
            email_id = json.load(response).get("id")
    except urllib.error.HTTPError as error:
        # Resend's error body names the problem (bad key, unverified domain...)
        # but never contains the code, so it's safe to log.
        detail = error.read().decode(errors="replace")[:500]
        error.close()
        logger.error("Resend refused the email: HTTP %s %s", error.code, detail)
        raise EmailSendError(f"Resend HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        logger.error("Couldn't reach Resend: %s", error)
        raise EmailSendError("Resend unreachable") from error
    logger.info("Sign-in code sent via Resend (id %s)", email_id)
