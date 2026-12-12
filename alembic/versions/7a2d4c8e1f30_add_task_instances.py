"""Add task instances (turns) and richer completions

Revision ID: 7a2d4c8e1f30
Revises: 3f1c9a7d2e4b
Create Date: 2026-12-10 12:00:00.000000

Adds:
  - task_instances: one row per turn of a task
  - instance_assignees: who is responsible for each turn
  - completion_participants: who actually did the work for a completion

Changes completions:
  - user_id is renamed to logged_by_id (who logged it)
  - instance_id links a completion to the turn it completed

Existing data:
  - every active task gets an open turn, with the first people_required
    users in its rotation responsible. Recurring tasks are due now,
    one-off tasks have no due date.
  - existing completions are counted as done by the person who logged them.

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "7a2d4c8e1f30"
down_revision: Union[str, Sequence[str], None] = "3f1c9a7d2e4b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # --- task_instances ---
    op.create_table(
        "task_instances",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("due_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("rotation_start", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('open', 'done')", name="ck_task_instances_status"
        ),
        sa.CheckConstraint(
            "(status = 'open' AND completed_at IS NULL) OR "
            "(status = 'done' AND completed_at IS NOT NULL)",
            name="ck_task_instances_completed_at_matches_status",
        ),
    )
    op.create_index(op.f("ix_task_instances_id"), "task_instances", ["id"])
    op.create_index(op.f("ix_task_instances_task_id"), "task_instances", ["task_id"])
    # A task can have at most one open turn at a time
    op.create_index(
        "uq_task_instances_one_open_per_task",
        "task_instances",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )

    # --- instance_assignees ---
    op.create_table(
        "instance_assignees",
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["instance_id"], ["task_instances.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("instance_id", "user_id"),
    )

    # --- completions ---
    op.alter_column("completions", "user_id", new_column_name="logged_by_id")
    op.add_column("completions", sa.Column("instance_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "completions_instance_id_fkey",
        "completions",
        "task_instances",
        ["instance_id"],
        ["id"],
    )
    op.create_unique_constraint(
        "completions_instance_id_key", "completions", ["instance_id"]
    )

    # --- completion_participants ---
    op.create_table(
        "completion_participants",
        sa.Column("completion_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["completion_id"], ["completions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("completion_id", "user_id"),
    )

    # --- backfill ---
    # Existing completions: the person who logged it did it
    op.execute(
        sa.text("""
        INSERT INTO completion_participants (completion_id, user_id)
        SELECT id, logged_by_id FROM completions
    """)
    )

    # Every active task gets an open turn
    op.execute(
        sa.text("""
        INSERT INTO task_instances (task_id, due_at, status, rotation_start, created_at)
        SELECT id,
               CASE WHEN schedule_type = 'recurring'
                    THEN NOW() AT TIME ZONE 'utc' END,
               'open',
               0,
               NOW() AT TIME ZONE 'utc'
        FROM tasks
        WHERE is_active = true
    """)
    )

    # The first people_required users in each rotation are responsible
    op.execute(
        sa.text("""
        INSERT INTO instance_assignees (instance_id, user_id)
        SELECT ti.id, ta.user_id
        FROM task_instances ti
        JOIN tasks t ON t.id = ti.task_id
        JOIN task_assignments ta ON ta.task_id = t.id
        WHERE ta.position < t.people_required
    """)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("completion_participants")

    op.drop_constraint("completions_instance_id_key", "completions", type_="unique")
    op.drop_constraint(
        "completions_instance_id_fkey", "completions", type_="foreignkey"
    )
    op.drop_column("completions", "instance_id")
    op.alter_column("completions", "logged_by_id", new_column_name="user_id")

    op.drop_table("instance_assignees")

    op.drop_index("uq_task_instances_one_open_per_task", table_name="task_instances")
    op.drop_index(op.f("ix_task_instances_task_id"), table_name="task_instances")
    op.drop_index(op.f("ix_task_instances_id"), table_name="task_instances")
    op.drop_table("task_instances")
