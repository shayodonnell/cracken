from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.database import Base

# Association table for task-user assignments
task_assignments = Table(
    "task_assignments",
    Base.metadata,
    Column(
        "task_id", Integer, ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    ),
    Column(
        "user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    ),
    Column("assigned_at", DateTime, default=datetime.utcnow, nullable=False),
    # The user's place in the task's rotation (0 = first)
    Column("position", Integer, nullable=False),
    UniqueConstraint("task_id", "position", name="uq_task_assignments_task_position"),
    # Created by migration ed709735ad49; listed here so `alembic check` sees no drift.
    # user_id: find a user's tasks. task_id: find a task's assignees.
    Index("idx_task_assignments_task_id", "task_id"),
    Index("idx_task_assignments_user_id", "user_id"),
)

# Allowed values for Task.schedule_type
SCHEDULE_ONE_OFF = "one_off"
SCHEDULE_RECURRING = "recurring"


class Task(Base):
    """Task model representing chores/tasks within a group."""

    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    emoji = Column(String(10), nullable=True)  # Unicode emoji representation
    category = Column(String(50), nullable=True)  # e.g., 'cleaning', 'cooking', 'pets'
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)  # Soft delete capability

    # Scheduling
    schedule_type = Column(
        String(20),
        nullable=False,
        default=SCHEDULE_ONE_OFF,
        server_default=SCHEDULE_ONE_OFF,
    )
    interval_days = Column(Integer, nullable=True)  # How often a recurring task repeats
    people_required = Column(
        Integer, nullable=False, default=1, server_default="1"
    )  # People per turn

    __table_args__ = (
        CheckConstraint(
            "schedule_type IN ('one_off', 'recurring')",
            name="ck_tasks_schedule_type",
        ),
        CheckConstraint(
            "(schedule_type = 'one_off' AND interval_days IS NULL) OR "
            "(schedule_type = 'recurring' AND interval_days IS NOT NULL AND interval_days >= 1)",
            name="ck_tasks_interval_matches_schedule",
        ),
        CheckConstraint(
            "people_required >= 1", name="ck_tasks_people_required_positive"
        ),
    )

    # Relationships
    # Many-to-one with group
    group = relationship("Group", back_populates="tasks")

    # One-to-many with completions
    completions = relationship(
        "Completion", back_populates="task", cascade="all, delete-orphan"
    )

    # One-to-many with turns (task instances)
    instances = relationship(
        "TaskInstance", back_populates="task", cascade="all, delete-orphan"
    )

    # Turns owed between members after covers, oldest first
    owed_turns = relationship(
        "OwedTurn",
        back_populates="task",
        order_by="(OwedTurn.created_at, OwedTurn.id)",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    # The current open turn, if any
    open_instance = relationship(
        "TaskInstance",
        primaryjoin="and_(Task.id == TaskInstance.task_id, TaskInstance.status == 'open')",
        uselist=False,
        viewonly=True,
        lazy="selectin",
    )

    # Many-to-many with users (assigned users), in rotation order
    assigned_users = relationship(
        "User",
        secondary=task_assignments,
        back_populates="assigned_tasks",
        order_by=task_assignments.c.position,
        viewonly=True,  # Assignments are written directly so position is always set
        lazy="selectin",  # Eager load to avoid N+1 queries
    )
