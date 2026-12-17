from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, Table
from sqlalchemy.orm import relationship

from app.core import clock
from app.database import Base

# Who actually did the work for a completion (can be several people,
# and need not be the people who were responsible for the turn)
completion_participants = Table(
    "completion_participants",
    Base.metadata,
    Column(
        "completion_id",
        Integer,
        ForeignKey("completions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    ),
)


class Completion(Base):
    """A logbook entry: a turn of a task was done."""

    __tablename__ = "completions"

    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(Integer, ForeignKey("tasks.id"), nullable=False)
    # The turn this completes. Empty for completions logged before turns existed.
    instance_id = Column(
        Integer, ForeignKey("task_instances.id"), nullable=True, unique=True
    )
    # Who pressed the button (may differ from who did the work).
    # Empty once that person has deleted their account.
    logged_by_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Denormalized for query performance
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    completed_at = Column(DateTime, default=clock.utcnow, nullable=False)

    # Relationships
    task = relationship("Task", back_populates="completions")
    instance = relationship("TaskInstance")
    logged_by = relationship("User", back_populates="logged_completions")
    done_by = relationship("User", secondary=completion_participants, lazy="selectin")
    group = relationship("Group")

    # Indexes for optimized queries
    __table_args__ = (
        # Composite index for finding most recent completion per task
        Index("ix_completions_task_time", "task_id", "completed_at"),
        # Composite index for who logged what in a group
        Index(
            "ix_completions_group_user_time", "group_id", "logged_by_id", "completed_at"
        ),
    )
