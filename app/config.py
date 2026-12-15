from typing import Annotated, Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# The placeholder SECRET_KEY shipped in .env.example. Anyone can read it on
# GitHub, so tokens signed with it could be forged: never run with it.
EXAMPLE_SECRET_KEY = "your-secret-key-here-generate-with-openssl-rand-hex-32"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=True)

    # "development" (default) or "production". Production turns on the
    # safety checks below and hides the API docs unless asked for.
    ENVIRONMENT: Literal["development", "production"] = "development"

    # Database. Hosts such as Fly.io hand out "postgres://..." URLs; those
    # are rewritten to use the psycopg (v3) driver we install.
    DATABASE_URL: str
    # Optional direct (unpooled) URL for migrations. Fly's DATABASE_URL goes
    # through PgBouncer, which can't hold the session-level locks Alembic
    # takes, so migrations use this one when it is set.
    DIRECT_DATABASE_URL: str | None = None

    # JWT Security
    SECRET_KEY: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    # Refresh tokens last this long since they were last used
    REFRESH_TOKEN_EXPIRE_DAYS: int = 60

    # Sign in with Apple: the app's bundle ID(s), comma-separated. Apple's
    # identity tokens must be issued for one of these.
    APPLE_CLIENT_IDS: Annotated[list[str], NoDecode] = []

    # Sign in with Apple key, used to revoke a person's Apple sign-in when
    # they delete their account (Apple requires this). From the Apple
    # developer account: team ID, the key's ID, and the .p8 key's contents.
    # Unset means accounts are still deleted but Apple isn't told.
    APPLE_TEAM_ID: str | None = None
    APPLE_KEY_ID: str | None = None
    APPLE_PRIVATE_KEY: str | None = None

    # Email sign-in codes (app/services/email.py)
    # "console" logs codes instead of sending them (development and tests);
    # production refuses it. "resend" sends them through Resend, from
    # EMAIL_FROM (an address on a domain verified in Resend, optionally as
    # "Cracken <signin@example.com>") using RESEND_API_KEY.
    EMAIL_BACKEND: Literal["console", "resend"] = "console"
    EMAIL_FROM: str | None = None
    RESEND_API_KEY: str | None = None
    EMAIL_CODE_EXPIRE_MINUTES: int = 10
    EMAIL_CODE_MAX_ATTEMPTS: int = 5

    # Limits on sign-in, join-group and nudge requests (app/core/rate_limit.py)
    RATE_LIMIT_ENABLED: bool = True
    # Header the hosting proxy puts the real client IP in, e.g. Fly-Client-IP.
    # Only set this when every request comes through that proxy, since
    # clients could otherwise send the header themselves.
    CLIENT_IP_HEADER: str | None = None

    # Application
    PROJECT_NAME: str = "Cracken API"
    API_V1_PREFIX: str = "/api/v1"
    DEBUG: bool = False

    # Show /docs, /redoc and /openapi.json. Unset means: on in development,
    # off in production.
    DOCS_ENABLED: bool | None = None

    # Browser origins allowed to call the API (CORS), as a comma-separated
    # list, e.g. "https://app.example.com,http://localhost:3000".
    # Empty means no cross-origin browser requests are allowed.
    # NoDecode: read the raw string ourselves instead of expecting JSON.
    CORS_ORIGINS: Annotated[list[str], NoDecode] = []

    # Logging (app/core/observability.py). LOG_FORMAT unset means: JSON in
    # production, plain text in development.
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    LOG_FORMAT: Literal["json", "text"] | None = None

    # Error tracking. Unset SENTRY_DSN means errors are only logged.
    SENTRY_DSN: str | None = None
    SENTRY_RELEASE: str | None = None
    # Share of requests traced for performance (0 = errors only)
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0

    @field_validator("DATABASE_URL", "DIRECT_DATABASE_URL")
    @classmethod
    def use_psycopg_driver(cls, value: str | None) -> str | None:
        if value is None:
            return value
        for scheme in ("postgres://", "postgresql://"):
            if value.startswith(scheme):
                return "postgresql+psycopg://" + value[len(scheme) :]
        return value

    @property
    def migration_database_url(self) -> str:
        """URL for Alembic: the direct one if given, else DATABASE_URL."""
        return self.DIRECT_DATABASE_URL or self.DATABASE_URL

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [o.strip().rstrip("/") for o in value.split(",") if o.strip()]
        return value

    @field_validator("APPLE_CLIENT_IDS", mode="before")
    @classmethod
    def split_client_ids(cls, value: object) -> object:
        if isinstance(value, str):
            return [c.strip() for c in value.split(",") if c.strip()]
        return value

    @field_validator("APPLE_PRIVATE_KEY", mode="before")
    @classmethod
    def unescape_newlines(cls, value: object) -> object:
        # Env vars often carry the PEM's line breaks as a literal backslash-n
        if isinstance(value, str):
            return value.replace("\\n", "\n")
        return value

    @field_validator("SECRET_KEY")
    @classmethod
    def reject_example_secret_key(cls, value: str) -> str:
        if value == EXAMPLE_SECRET_KEY:
            raise ValueError(
                "SECRET_KEY is still the example value from .env.example. "
                "Generate your own with: openssl rand -hex 32"
            )
        return value

    @model_validator(mode="after")
    def check_production(self) -> "Settings":
        if self.ENVIRONMENT == "production":
            if self.DEBUG:
                raise ValueError("DEBUG must be off when ENVIRONMENT=production")
            if "*" in self.CORS_ORIGINS:
                raise ValueError(
                    "CORS_ORIGINS must list real origins, not '*', in production"
                )
            if self.EMAIL_BACKEND == "console":
                raise ValueError(
                    "EMAIL_BACKEND=console can't send sign-in codes: set "
                    "EMAIL_BACKEND=resend in production"
                )
        if self.EMAIL_BACKEND == "resend":
            missing = [
                name
                for name in ("RESEND_API_KEY", "EMAIL_FROM")
                if not getattr(self, name)
            ]
            if missing:
                raise ValueError(
                    f"EMAIL_BACKEND=resend needs {' and '.join(missing)} set"
                )
        return self

    @property
    def docs_enabled(self) -> bool:
        if self.DOCS_ENABLED is not None:
            return self.DOCS_ENABLED
        return self.ENVIRONMENT != "production"

    @property
    def log_format(self) -> str:
        if self.LOG_FORMAT is not None:
            return self.LOG_FORMAT
        return "json" if self.ENVIRONMENT == "production" else "text"


# Create a global settings instance
settings = Settings()
