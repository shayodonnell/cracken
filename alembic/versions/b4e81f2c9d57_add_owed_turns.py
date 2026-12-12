"""Add owed turns

Revision ID: b4e81f2c9d57
Revises: 7a2d4c8e1f30
Create Date: 2026-12-10 17:30:00.000000

Adds owed_turns: when someone covers a turn they weren't responsible
for, the person they covered for owes them a turn. It is paid back
(and the row deleted) the next time the person owed is on a turn.

No existing data is changed: covers logged before this migration
don't create debts.

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b4e81f2c9d57"
down_revision: Union[str, Sequence[str], None] = "7a2d4c8e1f30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "owed_turns",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("owed_by_id", sa.Integer(), nullable=False),
        sa.Column("owed_to_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "owed_by_id <> owed_to_id", name="ck_owed_turns_different_users"
        ),
        sa.ForeignKeyConstraint(["task_id"], ["tasks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owed_by_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owed_to_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_owed_turns_id"), "owed_turns", ["id"], unique=False)
    op.create_index(
        "ix_owed_turns_task_created",
        "owed_turns",
        ["task_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_owed_turns_task_created", table_name="owed_turns")
    op.drop_index(op.f("ix_owed_turns_id"), table_name="owed_turns")
    op.drop_table("owed_turns")
