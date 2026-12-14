"""Sending email. Only a console backend for now (see EMAIL_BACKEND)."""

import logging

from app.config import settings

logger = logging.getLogger("cracken.email")


def send_login_code(email: str, code: str) -> None:
    """Send a sign-in code to an email address."""
    if settings.EMAIL_BACKEND == "console":
        if settings.ENVIRONMENT == "production":
            logger.error("No email provider set up: sign-in code not sent")
        else:
            logger.warning("Sign-in code for %s: %s", email, code)
        return
    raise RuntimeError(f"Unknown EMAIL_BACKEND {settings.EMAIL_BACKEND!r}")
