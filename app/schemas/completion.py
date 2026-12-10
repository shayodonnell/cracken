"""Pydantic schemas for Completion model."""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, field_validator


class CompletionCreate(BaseModel):
    """Schema for logging a task as done. All fields are optional."""
    # Who actually did it. Defaults to the person logging it.
    # Set it to log on someone else's behalf.
    done_by_ids: Optional[List[int]] = None
    # Recurring tasks only: work out the next due date from the
    # original schedule (default) or from now.
    next_due_from: Literal["schedule", "completion"] = "schedule"

    @field_validator("done_by_ids")
    @classmethod
    def valid_done_by(cls, value: Optional[List[int]]) -> Optional[List[int]]:
        if value is not None:
            if not value:
                raise ValueError("done_by_ids must not be empty")
            if len(value) != len(set(value)):
                raise ValueError("done_by_ids must not contain duplicates")
        return value


class CompletionResponse(BaseModel):
    """Schema for the completion created when logging a task."""
    id: int
    task_id: int
    instance_id: Optional[int] = None
    group_id: int
    logged_by_id: int
    done_by_ids: List[int]
    completed_at: datetime

    model_config = ConfigDict(from_attributes=True)


class UserSummary(BaseModel):
    """Just enough about a user to show their name."""
    id: int
    name: str

    model_config = ConfigDict(from_attributes=True)


class CompletionLogEntry(BaseModel):
    """
    One entry in a group's logbook.

    If done_by differs from responsible, someone covered for (or helped)
    the people whose turn it was. responsible is empty for completions
    logged before turns existed.
    """
    id: int
    task_id: int
    task_name: str
    instance_id: Optional[int] = None
    due_at: Optional[datetime] = None
    completed_at: datetime
    logged_by: UserSummary
    done_by: List[UserSummary]
    responsible: List[UserSummary]
