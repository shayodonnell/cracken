"""Pydantic schemas for nudges."""

from datetime import datetime

from pydantic import BaseModel

from app.schemas.completion import UserSummary


class NudgeResponse(BaseModel):
    """A nudge, with enough context to show it."""

    id: int
    task_id: int
    task_name: str
    instance_id: int
    due_at: datetime | None = None
    from_user: UserSummary
    to_user: UserSummary
    created_at: datetime
    seen: bool
