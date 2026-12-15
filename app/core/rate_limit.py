"""Rate limits for endpoints that are easy to abuse.

Each limit allows `limit` requests per key in a fixed window that starts
with the first request. Counts live in the rate_limit_buckets table, so
they hold across all worker processes. Over the limit, the endpoint
answers 429 with a Retry-After header (seconds until the window ends).
"""

import math
import random
from dataclasses import dataclass
from datetime import timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import case, delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.core import clock
from app.models.rate_limit import RateLimitBucket


@dataclass(frozen=True)
class Limit:
    name: str
    limit: int
    window: timedelta


# Email codes: stop one address being bombed, and one client spraying many
EMAIL_START_PER_EMAIL = Limit("email-start:email", 5, timedelta(hours=1))
EMAIL_START_PER_IP = Limit("email-start:ip", 20, timedelta(hours=1))
# Each code already allows only EMAIL_CODE_MAX_ATTEMPTS guesses; this caps
# guessing across many addresses from one client
EMAIL_VERIFY_PER_IP = Limit("email-verify:ip", 30, timedelta(minutes=15))
APPLE_PER_IP = Limit("apple:ip", 30, timedelta(minutes=15))
# Refresh tokens are long random strings; this just stops hammering
REFRESH_PER_IP = Limit("refresh:ip", 60, timedelta(minutes=15))
# Invite code guessing
JOIN_GROUP_PER_USER = Limit("join:user", 10, timedelta(hours=1))
# On top of the once-a-day-per-turn cooldown
NUDGE_PER_USER = Limit("nudge:user", 30, timedelta(hours=1))

# Share of requests that also delete expired buckets, so the table stays small
PRUNE_CHANCE = 0.01


def client_ip(request: Request) -> str:
    """The caller's IP.

    With CLIENT_IP_HEADER set (Fly-Client-IP on Fly.io), it is read from that
    header, which the host's proxy sets. Otherwise it is the connection's
    address: behind another reverse proxy, run uvicorn with
    FORWARDED_ALLOW_IPS set to the proxy's address so this is the real client.
    """
    if settings.CLIENT_IP_HEADER:
        header = request.headers.get(settings.CLIENT_IP_HEADER, "").strip()
        if header:
            return header
    return request.client.host if request.client else "unknown"


def hit(db: Session, limit: Limit, subject: object) -> None:
    """Count one request for `subject` against `limit`; raise 429 if over it.

    Commits, so the count sticks even when the request then fails.
    """
    if not settings.RATE_LIMIT_ENABLED:
        return

    now = clock.utcnow()
    expired = RateLimitBucket.expires_at <= now
    stmt = insert(RateLimitBucket).values(
        key=f"{limit.name}:{subject}"[:320], hits=1, expires_at=now + limit.window
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[RateLimitBucket.key],
        set_={
            "hits": case((expired, 1), else_=RateLimitBucket.hits + 1),
            "expires_at": case(
                (expired, now + limit.window), else_=RateLimitBucket.expires_at
            ),
        },
    ).returning(RateLimitBucket.hits, RateLimitBucket.expires_at)
    hits, expires_at = db.execute(stmt).one()
    if random.random() < PRUNE_CHANCE:
        db.execute(delete(RateLimitBucket).where(RateLimitBucket.expires_at <= now))
    db.commit()

    if hits > limit.limit:
        retry_after = max(1, math.ceil((expires_at - now).total_seconds()))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests, try again later",
            headers={"Retry-After": str(retry_after)},
        )
