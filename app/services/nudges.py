"""Rules for nudging the people responsible for a turn."""

from datetime import datetime, timedelta
from typing import Optional

# How long someone must wait before nudging the same turn again
NUDGE_COOLDOWN = timedelta(hours=24)


def cooldown_remaining(last_nudged_at: Optional[datetime], now: datetime) -> Optional[timedelta]:
    """How long until this person may nudge the turn again, or None if they may now."""
    if last_nudged_at is None:
        return None
    remaining = last_nudged_at + NUDGE_COOLDOWN - now
    return remaining if remaining > timedelta(0) else None
