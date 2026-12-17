from sqlalchemy import Column, DateTime, Integer, String
from sqlalchemy.orm import relationship

from app.core import clock
from app.database import Base


class User(Base):
    """User model representing app users.

    There are no passwords: people sign in with Apple or with a one-time
    code sent to their email (see app/api/v1/auth.py).
    """

    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    # Stored lowercase
    email = Column(String(255), unique=True, index=True, nullable=False)
    # Apple's stable user identifier (the "sub" of their identity token),
    # set once the person has signed in with Apple
    apple_sub = Column(String(255), unique=True, nullable=True)
    name = Column(String(100), nullable=False)
    created_at = Column(DateTime, default=clock.utcnow, nullable=False)
    updated_at = Column(
        DateTime, default=clock.utcnow, onupdate=clock.utcnow, nullable=False
    )

    # Relationships
    # Many-to-many with groups through group_members association table
    groups = relationship("Group", secondary="group_members", back_populates="members")

    # One-to-many with completions
    # The database empties logged_by_id when the user is deleted
    logged_completions = relationship(
        "Completion", back_populates="logged_by", passive_deletes=True
    )

    # Many-to-many with tasks (assigned tasks)
    assigned_tasks = relationship(
        "Task",
        secondary="task_assignments",  # Reference by string to avoid circular import
        back_populates="assigned_users",
        viewonly=True,  # Written via task_assignments directly (see Task.assigned_users)
    )
