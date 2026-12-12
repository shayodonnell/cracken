from datetime import datetime

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer
from sqlalchemy.orm import relationship

from app.database import Base


class OwedTurn(Base):
    """
    A turn one person owes another on a task, because they were covered for.

    Created when someone does a turn they weren't responsible for. Paid
    back (and deleted) when the person owed is next on a turn: the person
    who owes takes their place.
    """

    __tablename__ = "owed_turns"

    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(
        Integer, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    # Who was covered for, and so owes a turn
    owed_by_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # Who did the covering, and so is owed a turn
    owed_to_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    task = relationship("Task", back_populates="owed_turns")

    __table_args__ = (
        CheckConstraint(
            "owed_by_id <> owed_to_id", name="ck_owed_turns_different_users"
        ),
        # Debts are read per task, oldest first
        Index("ix_owed_turns_task_created", "task_id", "created_at"),
    )
