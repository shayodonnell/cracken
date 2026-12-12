from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    text,
)
from sqlalchemy.orm import relationship

from app.database import Base

# Who is responsible for a particular turn
instance_assignees = Table(
    "instance_assignees",
    Base.metadata,
    Column(
        "instance_id",
        Integer,
        ForeignKey("task_instances.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    ),
)

# Allowed values for TaskInstance.status
INSTANCE_OPEN = "open"
INSTANCE_DONE = "done"


class TaskInstance(Base):
    """One turn of a task: who is responsible, when it is due, and whether it is done."""

    __tablename__ = "task_instances"

    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(
        Integer, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    due_at = Column(DateTime, nullable=True)  # Optional for one-off tasks
    status = Column(String(10), nullable=False, default=INSTANCE_OPEN)
    # Rotation position this turn started at; the next turn continues from here
    rotation_start = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    completed_at = Column(DateTime, nullable=True)

    task = relationship("Task", back_populates="instances")
    assignees = relationship("User", secondary=instance_assignees, lazy="selectin")

    __table_args__ = (
        CheckConstraint("status IN ('open', 'done')", name="ck_task_instances_status"),
        CheckConstraint(
            "(status = 'open' AND completed_at IS NULL) OR "
            "(status = 'done' AND completed_at IS NOT NULL)",
            name="ck_task_instances_completed_at_matches_status",
        ),
        # A task can have at most one open turn at a time
        Index(
            "uq_task_instances_one_open_per_task",
            "task_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )
