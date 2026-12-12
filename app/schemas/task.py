"""Pydantic schemas for Task model."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core import clock

ScheduleType = Literal["one_off", "recurring"]


def check_schedule(schedule_type: str | None, interval_days: int | None) -> None:
    """A recurring task needs an interval; a one-off task must not have one."""
    if schedule_type == "recurring" and interval_days is None:
        raise ValueError("interval_days is required for a recurring task")
    if schedule_type == "one_off" and interval_days is not None:
        raise ValueError("interval_days must be empty for a one-off task")


def check_unique_ids(user_ids: list[int] | None) -> list[int] | None:
    """Each user can only appear once in a rotation."""
    if user_ids is not None and len(user_ids) != len(set(user_ids)):
        raise ValueError("assigned_user_ids must not contain duplicates")
    return user_ids


class TaskBase(BaseModel):
    """Base task schema with common fields."""

    name: str
    emoji: str | None = None
    category: str | None = None


class TaskCreate(TaskBase):
    """Schema for creating a new task."""

    # Order matters: it is the rotation order.
    # If omitted, all current group members are assigned.
    assigned_user_ids: list[int] | None = None
    schedule_type: ScheduleType = "one_off"
    interval_days: int | None = Field(None, ge=1)
    people_required: int = Field(1, ge=1)
    # When the first turn is due. Required for recurring tasks,
    # optional for one-off tasks. Times without a timezone are taken as UTC.
    due_at: datetime | None = None

    _unique_ids = field_validator("assigned_user_ids")(check_unique_ids)

    @field_validator("due_at")
    @classmethod
    def due_at_to_utc(cls, value: datetime | None) -> datetime | None:
        return clock.to_naive_utc(value) if value is not None else None

    @model_validator(mode="after")
    def validate_schedule(self) -> "TaskCreate":
        check_schedule(self.schedule_type, self.interval_days)
        if self.schedule_type == "recurring" and self.due_at is None:
            raise ValueError("due_at is required for a recurring task")
        return self


class TaskUpdate(BaseModel):
    """Schema for updating task information."""

    name: str | None = None
    emoji: str | None = None
    category: str | None = None
    schedule_type: ScheduleType | None = None
    interval_days: int | None = Field(None, ge=1)
    people_required: int | None = Field(None, ge=1)
    # Schedule rules are checked in the endpoint, against the task's
    # current values, since a partial update may change only one field.

    @field_validator("name", "schedule_type", "people_required")
    @classmethod
    def not_null(cls, value: Any) -> Any:
        """These fields may be left out, but not set to null."""
        if value is None:
            raise ValueError("cannot be null")
        return value


def in_rotation_order(user_ids: list[int], rotation: list[int]) -> list[int]:
    """Sort user IDs by their place in the rotation (anyone not in it goes last)."""
    place = {user_id: i for i, user_id in enumerate(rotation)}
    return sorted(
        user_ids, key=lambda user_id: (place.get(user_id, len(rotation)), user_id)
    )


class TurnResponse(BaseModel):
    """The current open turn of a task."""

    instance_id: int
    due_at: datetime | None = None
    responsible_user_ids: list[int]
    is_overdue: bool


class OwedTurnResponse(BaseModel):
    """A turn one member owes another on this task, after being covered for."""

    owed_by_user_id: int
    owed_to_user_id: int
    created_at: datetime


class TaskResponse(TaskBase):
    """Schema for task responses."""

    id: int
    group_id: int
    created_at: datetime
    is_active: bool
    schedule_type: ScheduleType
    interval_days: int | None = None
    people_required: int
    assigned_user_ids: list[int] = []  # In rotation order
    # The open turn, or None if there isn't one (e.g. a finished one-off task)
    current_turn: TurnResponse | None = None
    # Turns owed after covers, oldest first (paid back oldest first)
    owed_turns: list[OwedTurnResponse] = []

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def extract_assigned_users(cls, data: Any) -> Any:
        """Extract user IDs from assigned_users relationship."""
        if isinstance(data, dict):
            return data

        # Data is a SQLAlchemy model object (Task)
        if hasattr(data, "assigned_users"):
            # Create a dict from the model attributes
            result = {}
            for field in [
                "id",
                "name",
                "emoji",
                "category",
                "group_id",
                "created_at",
                "is_active",
                "schedule_type",
                "interval_days",
                "people_required",
            ]:
                if hasattr(data, field):
                    result[field] = getattr(data, field)

            # Extract assigned user IDs
            assigned_users = getattr(data, "assigned_users", [])
            result["assigned_user_ids"] = [user.id for user in assigned_users]

            # Current open turn
            instance = getattr(data, "open_instance", None)
            if instance is not None:
                result["current_turn"] = {
                    "instance_id": instance.id,
                    "due_at": instance.due_at,
                    "responsible_user_ids": in_rotation_order(
                        [user.id for user in instance.assignees],
                        result["assigned_user_ids"],
                    ),
                    "is_overdue": instance.due_at is not None
                    and instance.due_at < clock.utcnow(),
                }

            result["owed_turns"] = [
                {
                    "owed_by_user_id": debt.owed_by_id,
                    "owed_to_user_id": debt.owed_to_id,
                    "created_at": debt.created_at,
                }
                for debt in getattr(data, "owed_turns", [])
            ]

            return result

        return data


class TaskAssignmentUpdate(BaseModel):
    """Schema for updating task assignments."""

    assigned_user_ids: list[int]  # In rotation order

    _unique_ids = field_validator("assigned_user_ids")(check_unique_ids)

    model_config = ConfigDict(from_attributes=True)
