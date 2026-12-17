"""Security utilities: JWT access tokens, refresh tokens and one-time email codes."""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from app.config import settings

# JWT configuration
ALGORITHM = "HS256"


def generate_email_code() -> str:
    """A random 6-digit code, e.g. "042917"."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_email_code(email: str, code: str) -> str:
    """
    HMAC of a code, tied to the email it was sent to.

    A fast keyed hash is enough here: codes expire in minutes and allow only
    a few guesses, and without SECRET_KEY the stored hashes can't be checked.
    """
    message = f"{email}:{code}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()


def email_code_matches(email: str, code: str, code_hash: str) -> bool:
    return hmac.compare_digest(hash_email_code(email, code), code_hash)


def create_access_token(
    data: dict[str, Any], expires_delta: timedelta | None = None
) -> str:
    """
    Create a JWT access token.

    Args:
        data: Dictionary containing the payload data (e.g., user_id, email)
        expires_delta: Optional custom expiration time

    Returns:
        Encoded JWT token string
    """
    to_encode = data.copy()

    # Set expiration time
    if expires_delta:
        expire = datetime.now(UTC) + expires_delta
    else:
        expire = datetime.now(UTC) + timedelta(
            minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
        )

    to_encode.update({"exp": expire})

    # Encode and return the JWT token
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def decode_token(token: str) -> dict[str, Any]:
    """
    Decode and verify a JWT token.

    Args:
        token: JWT token string

    Returns:
        Decoded payload dictionary

    Raises:
        jwt.InvalidTokenError: If token is invalid or expired
    """
    payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
    return payload


def generate_refresh_token() -> str:
    """A random, URL-safe refresh token (256 bits)."""
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> str:
    """
    SHA-256 of a refresh token, for storing and looking it up.

    Unlike email codes, refresh tokens are long and random, so a plain hash
    can't be reversed by guessing.
    """
    return hashlib.sha256(token.encode()).hexdigest()
