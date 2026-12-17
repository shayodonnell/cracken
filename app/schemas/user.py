"""Pydantic schemas for User model and sign-in."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


def _lower(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


class UserBase(BaseModel):
    """Base user schema with common fields."""

    email: EmailStr
    name: str


class UserUpdate(BaseModel):
    """Change the signed-in user's profile. Only the name can change."""

    name: str = Field(min_length=1, max_length=100)

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class UserResponse(UserBase):
    """Schema for user responses."""

    id: int
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class EmailCodeRequest(BaseModel):
    """Ask for a sign-in code to be emailed."""

    email: EmailStr

    _lower_email = field_validator("email", mode="before")(_lower)


class EmailCodeVerify(BaseModel):
    """Sign in with the code from the email."""

    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$")
    # Used only if this creates a new account; defaults to the email's name part
    name: str | None = Field(default=None, min_length=1, max_length=100)

    _lower_email = field_validator("email", mode="before")(_lower)


class AppleSignIn(BaseModel):
    """Sign in with Apple, from the app's ASAuthorizationAppleIDCredential."""

    identity_token: str
    # The raw nonce the app generated (its SHA-256 went to Apple)
    nonce: str | None = None
    # Apple only gives the app the person's name the first time they sign in
    name: str | None = Field(default=None, min_length=1, max_length=100)


class AccountDelete(BaseModel):
    """Optional details when deleting the signed-in account."""

    # For accounts that use Sign in with Apple: a fresh authorization code
    # from ASAuthorizationAppleIDCredential, so the server can revoke the
    # app's access to the person's Apple ID (Apple requires this).
    apple_authorization_code: str | None = Field(default=None, min_length=1)


class Token(BaseModel):
    """Tokens from signing in or refreshing.

    Send access_token as a Bearer token; it lasts ACCESS_TOKEN_EXPIRE_MINUTES.
    When it runs out, swap refresh_token for new tokens at /auth/refresh.
    """

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    # Seconds until access_token runs out
    expires_in: int
    # True when this sign-in created the account (the app can ask for a name)
    is_new_user: bool = False


class RefreshRequest(BaseModel):
    """A refresh token, to swap for new tokens or to revoke."""

    refresh_token: str = Field(min_length=1, max_length=200)


class TokenData(BaseModel):
    """Schema for decoded token data."""

    user_id: int | None = None
    email: str | None = None
