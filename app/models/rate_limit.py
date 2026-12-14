from sqlalchemy import Column, DateTime, Integer, String

from app.database import Base


class RateLimitBucket(Base):
    """Requests counted against one rate limit key in its current window.

    Kept in the database, not in memory, so the count is shared by every
    API worker process. See app/core/rate_limit.py.
    """

    __tablename__ = "rate_limit_buckets"

    # e.g. "email-start:email:a@b.com" or "join:user:42"
    key = Column(String(320), primary_key=True)
    hits = Column(Integer, nullable=False)
    # When this window ends and counting starts again from zero
    expires_at = Column(DateTime, nullable=False, index=True)
