from datetime import datetime

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer
from sqlalchemy.orm import relationship

from app.database import Base


class Nudge(Base):
    """A reminder from one member to someone responsible for an open turn."""

    __tablename__ = "nudges"

    id = Column(Integer, primary_key=True, index=True)
    instance_id = Column(
        Integer, ForeignKey("task_instances.id", ondelete="CASCADE"), nullable=False
    )
    from_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    to_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    # When the person nudged marked it as read
    seen_at = Column(DateTime, nullable=True)

    instance = relationship("TaskInstance")
    from_user = relationship("User", foreign_keys=[from_user_id])
    to_user = relationship("User", foreign_keys=[to_user_id])

    __table_args__ = (
        CheckConstraint("from_user_id <> to_user_id", name="ck_nudges_not_self"),
        # "Nudges I've received", newest first
        Index("ix_nudges_to_user_created", "to_user_id", "created_at"),
        # Rate limit: has this person nudged this turn recently?
        Index(
            "ix_nudges_instance_from_created",
            "instance_id",
            "from_user_id",
            "created_at",
        ),
    )
