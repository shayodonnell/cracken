"""Sign in with Apple: verifying identity tokens, and revoking sign-in.

The iOS app gets an identity token (a JWT signed by Apple) from
AuthenticationServices and sends it to POST /auth/apple. We check Apple's
signature, that it was issued for our app, and that it hasn't expired.
"""

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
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


# --- Revoking sign-in when an account is deleted ---

APPLE_TOKEN_URL = "https://appleid.apple.com/auth/token"
APPLE_REVOKE_URL = "https://appleid.apple.com/auth/revoke"


class AppleRevokeError(Exception):
    """Apple's sign-in for this person could not be revoked."""


def revoke_configured() -> bool:
    return bool(
        settings.APPLE_CLIENT_IDS
        and settings.APPLE_TEAM_ID
        and settings.APPLE_KEY_ID
        and settings.APPLE_PRIVATE_KEY
    )


def _client_secret() -> str:
    """The short-lived JWT Apple's token endpoints take as client_secret."""
    now = int(time.time())
    return jwt.encode(
        {
            "iss": settings.APPLE_TEAM_ID,
            "iat": now,
            "exp": now + 300,
            "aud": APPLE_ISSUER,
            "sub": settings.APPLE_CLIENT_IDS[0],
        },
        settings.APPLE_PRIVATE_KEY,
        algorithm="ES256",
        headers={"kid": settings.APPLE_KEY_ID},
    )


def post_form(url: str, data: dict) -> dict:
    """POST a form to Apple and return the JSON reply (replaced in tests)."""
    request = urllib.request.Request(
        url,
        data=urllib.parse.urlencode(data).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read()
    except (urllib.error.URLError, TimeoutError) as e:
        raise AppleRevokeError(str(e)) from e
    return json.loads(body) if body.strip() else {}


def revoke_sign_in(authorization_code: str) -> None:
    """
    Revoke the app's Sign in with Apple access for a person who is deleting
    their account, so Apple stops listing the app for their Apple ID.

    authorization_code: a fresh code from the app's Sign in with Apple
    request, which we swap for a refresh token and then revoke.
    """
    if not revoke_configured():
        raise AppleRevokeError("Apple key is not configured")
    client = {
        "client_id": settings.APPLE_CLIENT_IDS[0],
        "client_secret": _client_secret(),
    }
    tokens = post_form(
        APPLE_TOKEN_URL,
        {**client, "code": authorization_code, "grant_type": "authorization_code"},
    )
    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        raise AppleRevokeError("Apple returned no refresh token")
    post_form(
        APPLE_REVOKE_URL,
        {**client, "token": refresh_token, "token_type_hint": "refresh_token"},
    )
