"""Current time, in one place so tests can control it.

Call it as `clock.utcnow()` (not `from app.core.clock import utcnow`),
so that tests can replace it with monkeypatch.
"""

from datetime import datetime, timezone


def utcnow() -> datetime:
    """Current UTC time as a naive datetime, matching how the database stores times."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_naive_utc(value: datetime) -> datetime:
    """Convert a datetime to naive UTC. Naive input is assumed to already be UTC."""
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value
