"""Add nudges

Revision ID: c9d3a6f1e8b2
Revises: b4e81f2c9d57
Create Date: 2026-12-10 18:15:00.000000

Adds nudges: a reminder from one member to someone responsible for
an open turn, with when it was sent and when it was seen.

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c9d3a6f1e8b2"
down_revision: Union[str, Sequence[str], None] = "b4e81f2c9d57"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "nudges",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("from_user_id", sa.Integer(), nullable=False),
        sa.Column("to_user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("seen_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("from_user_id <> to_user_id", name="ck_nudges_not_self"),
        sa.ForeignKeyConstraint(
            ["instance_id"], ["task_instances.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["from_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["to_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_nudges_id"), "nudges", ["id"], unique=False)
    op.create_index(
        "ix_nudges_to_user_created",
        "nudges",
        ["to_user_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_nudges_instance_from_created",
        "nudges",
        ["instance_id", "from_user_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_nudges_instance_from_created", table_name="nudges")
    op.drop_index("ix_nudges_to_user_created", table_name="nudges")
    op.drop_index(op.f("ix_nudges_id"), table_name="nudges")
    op.drop_table("nudges")
