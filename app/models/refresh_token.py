from sqlalchemy import Column, DateTime, ForeignKey, Integer, String

from app.core import clock
from app.database import Base


class RefreshToken(Base):
    """A refresh token, swapped for a new access token at /auth/refresh.

    Only a SHA-256 of the token is stored. Each refresh uses the token up and
    issues a new one in the same family (one family per sign-in, i.e. per
    device). If a used token comes back, someone has a stolen copy, so the
    whole family is revoked.
    """

    __tablename__ = "refresh_tokens"

    id = Column(Integer, primary_key=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash = Column(String(64), unique=True, nullable=False)
    # Shared by every token rotated from the same sign-in
    family_id = Column(String(32), nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    # Set when swapped for a new token, or on logout / reuse
    revoked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=clock.utcnow, nullable=False)
