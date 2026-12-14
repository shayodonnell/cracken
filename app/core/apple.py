"""Verifying Sign in with Apple identity tokens.

The iOS app gets an identity token (a JWT signed by Apple) from
AuthenticationServices and sends it to POST /auth/apple. We check Apple's
signature, that it was issued for our app, and that it hasn't expired.
"""

import hashlib
import hmac
from dataclasses import dataclass

import jwt

from app.config import settings

APPLE_ISSUER = "https://appleid.apple.com"
APPLE_KEYS_URL = "https://appleid.apple.com/auth/keys"

# Fetches and caches Apple's public keys
_jwks_client = jwt.PyJWKClient(APPLE_KEYS_URL, cache_keys=True)


class AppleTokenError(Exception):
    """The identity token is not valid for this app."""


@dataclass
class AppleIdentity:
    sub: str
    email: str | None
    email_verified: bool


def get_signing_key(token: str):
    """Apple's public key for this token (replaced in tests)."""
    return _jwks_client.get_signing_key_from_jwt(token).key


def _is_true(value: object) -> bool:
    # Apple sends booleans as either true or "true"
    return value is True or value == "true"


def verify_identity_token(token: str, raw_nonce: str | None = None) -> AppleIdentity:
    """
    Check an Apple identity token and return who it identifies.

    raw_nonce: the nonce the app generated. The app passes its SHA-256 to
    Apple, which puts that hash in the token, so a stolen token can't be
    replayed by someone who doesn't know the nonce.
    """
    if not settings.APPLE_CLIENT_IDS:
        raise AppleTokenError("Sign in with Apple is not configured")
    try:
        claims = jwt.decode(
            token,
            get_signing_key(token),
            algorithms=["RS256"],
            audience=settings.APPLE_CLIENT_IDS,
            issuer=APPLE_ISSUER,
            options={"require": ["sub", "exp", "iat"]},
        )
    except (jwt.InvalidTokenError, jwt.PyJWKClientError) as e:
        raise AppleTokenError(str(e)) from e

    if raw_nonce is not None:
        expected = hashlib.sha256(raw_nonce.encode()).hexdigest()
        if not hmac.compare_digest(str(claims.get("nonce", "")), expected):
            raise AppleTokenError("Nonce does not match")

    email = claims.get("email")
    return AppleIdentity(
        sub=claims["sub"],
        email=email.lower() if email else None,
        email_verified=_is_true(claims.get("email_verified")),
    )
