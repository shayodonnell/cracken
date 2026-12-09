"""Pydantic schemas for Task model."""

from datetime import datetime
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ScheduleType = Literal["one_off", "recurring"]


def check_schedule(schedule_type: Optional[str], interval_days: Optional[int]) -> None:
    """A recurring task needs an interval; a one-off task must not have one."""
    if schedule_type == "recurring" and interval_days is None:
        raise ValueError("interval_days is required for a recurring task")
    if schedule_type == "one_off" and interval_days is not None:
        raise ValueError("interval_days must be empty for a one-off task")


def check_unique_ids(user_ids: Optional[List[int]]) -> Optional[List[int]]:
    """Each user can only appear once in a rotation."""
    if user_ids is not None and len(user_ids) != len(set(user_ids)):
        raise ValueError("assigned_user_ids must not contain duplicates")
    return user_ids


class TaskBase(BaseModel):
    """Base task schema with common fields."""
    name: str
    emoji: Optional[str] = None
    category: Optional[str] = None


class TaskCreate(TaskBase):
    """Schema for creating a new task."""
    # Order matters: it is the rotation order.
    # If omitted, all current group members are assigned.
    assigned_user_ids: Optional[List[int]] = None
    schedule_type: ScheduleType = "one_off"
    interval_days: Optional[int] = Field(None, ge=1)
    people_required: int = Field(1, ge=1)

    _unique_ids = field_validator("assigned_user_ids")(check_unique_ids)

    @model_validator(mode="after")
    def validate_schedule(self) -> "TaskCreate":
        check_schedule(self.schedule_type, self.interval_days)
        return self


class TaskUpdate(BaseModel):
    """Schema for updating task information."""
    name: Optional[str] = None
    emoji: Optional[str] = None
    category: Optional[str] = None
    schedule_type: Optional[ScheduleType] = None
    interval_days: Optional[int] = Field(None, ge=1)
    people_required: Optional[int] = Field(None, ge=1)
    # Schedule rules are checked in the endpoint, against the task's
    # current values, since a partial update may change only one field.

    @field_validator("name", "schedule_type", "people_required")
    @classmethod
    def not_null(cls, value: Any) -> Any:
        """These fields may be left out, but not set to null."""
        if value is None:
            raise ValueError("cannot be null")
        return value


class TaskResponse(TaskBase):
    """Schema for task responses."""
    id: int
    group_id: int
    created_at: datetime
    is_active: bool
    schedule_type: ScheduleType
    interval_days: Optional[int] = None
    people_required: int
    assigned_user_ids: List[int] = []  # In rotation order

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode='before')
    @classmethod
    def extract_assigned_users(cls, data: Any) -> Any:
        """Extract user IDs from assigned_users relationship."""
        if isinstance(data, dict):
            return data

        # Data is a SQLAlchemy model object (Task)
        if hasattr(data, 'assigned_users'):
            # Create a dict from the model attributes
            result = {}
            for field in [
                'id', 'name', 'emoji', 'category', 'group_id', 'created_at', 'is_active',
                'schedule_type', 'interval_days', 'people_required',
            ]:
                if hasattr(data, field):
                    result[field] = getattr(data, field)

            # Extract assigned user IDs
            assigned_users = getattr(data, 'assigned_users', [])
            result['assigned_user_ids'] = [user.id for user in assigned_users]

            return result

        return data


class TaskAssignmentUpdate(BaseModel):
    """Schema for updating task assignments."""
    assigned_user_ids: List[int]  # In rotation order

    _unique_ids = field_validator("assigned_user_ids")(check_unique_ids)

    model_config = ConfigDict(from_attributes=True)
