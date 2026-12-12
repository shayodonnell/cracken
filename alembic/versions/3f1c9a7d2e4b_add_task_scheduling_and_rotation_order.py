"""Add task scheduling fields and rotation order

Revision ID: 3f1c9a7d2e4b
Revises: ed709735ad49
Create Date: 2026-12-09 12:00:00.000000

Adds to tasks:
  - schedule_type: 'one_off' or 'recurring'
  - interval_days: how often a recurring task repeats (NULL for one-off tasks)
  - people_required: how many people are responsible per turn

Adds to task_assignments:
  - position: the user's place in the task's rotation (0, 1, 2, ...)

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "3f1c9a7d2e4b"
down_revision: Union[str, Sequence[str], None] = "ed709735ad49"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # --- tasks ---
    # server_default fills in existing rows, so they become one-off,
    # single-person tasks (the closest match to how they behave today).
    op.add_column(
        "tasks",
        sa.Column(
            "schedule_type", sa.String(20), nullable=False, server_default="one_off"
        ),
    )
    op.add_column("tasks", sa.Column("interval_days", sa.Integer(), nullable=True))
    op.add_column(
        "tasks",
        sa.Column("people_required", sa.Integer(), nullable=False, server_default="1"),
    )

    op.create_check_constraint(
        "ck_tasks_schedule_type",
        "tasks",
        "schedule_type IN ('one_off', 'recurring')",
    )
    # A recurring task must say how often it repeats; a one-off task must not.
    op.create_check_constraint(
        "ck_tasks_interval_matches_schedule",
        "tasks",
        "(schedule_type = 'one_off' AND interval_days IS NULL) OR "
        "(schedule_type = 'recurring' AND interval_days IS NOT NULL AND interval_days >= 1)",
    )
    op.create_check_constraint(
        "ck_tasks_people_required_positive",
        "tasks",
        "people_required >= 1",
    )

    # --- task_assignments ---
    # Add as nullable first, backfill, then make it NOT NULL.
    op.add_column(
        "task_assignments", sa.Column("position", sa.Integer(), nullable=True)
    )

    # Existing assignments get an order based on when they were assigned
    # (user_id breaks ties, as many rows share the same timestamp).
    op.execute(
        sa.text("""
        UPDATE task_assignments ta
        SET position = ordered.pos
        FROM (
            SELECT task_id, user_id,
                   ROW_NUMBER() OVER (
                       PARTITION BY task_id ORDER BY assigned_at, user_id
                   ) - 1 AS pos
            FROM task_assignments
        ) AS ordered
        WHERE ta.task_id = ordered.task_id AND ta.user_id = ordered.user_id
    """)
    )

    op.alter_column("task_assignments", "position", nullable=False)

    # Two users can't share the same place in one task's rotation.
    op.create_unique_constraint(
        "uq_task_assignments_task_position",
        "task_assignments",
        ["task_id", "position"],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        "uq_task_assignments_task_position", "task_assignments", type_="unique"
    )
    op.drop_column("task_assignments", "position")

    op.drop_constraint("ck_tasks_people_required_positive", "tasks", type_="check")
    op.drop_constraint("ck_tasks_interval_matches_schedule", "tasks", type_="check")
    op.drop_constraint("ck_tasks_schedule_type", "tasks", type_="check")
    op.drop_column("tasks", "people_required")
    op.drop_column("tasks", "interval_days")
    op.drop_column("tasks", "schedule_type")
