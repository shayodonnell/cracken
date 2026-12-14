"""Let accounts be deleted

Revision ID: a8c4e2f6b1d3
Revises: a8c2e6f4b1d3
Create Date: 2026-12-14 22:30:00.000000

When a user is deleted, the completions they logged stay in the group's
logbook with no logger, and groups they created forget who created them.

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a8c4e2f6b1d3"
down_revision: Union[str, Sequence[str], None] = "a8c2e6f4b1d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Named for the column's old name, user_id (renamed in 7a2d4c8e1f30)
    op.drop_constraint("completions_user_id_fkey", "completions", type_="foreignkey")
    op.create_foreign_key(
        "completions_logged_by_id_fkey",
        "completions",
        "users",
        ["logged_by_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.alter_column(
        "completions", "logged_by_id", existing_type=sa.Integer(), nullable=True
    )

    op.drop_constraint("groups_created_by_fkey", "groups", type_="foreignkey")
    op.create_foreign_key(
        "groups_created_by_fkey",
        "groups",
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("groups_created_by_fkey", "groups", type_="foreignkey")
    op.create_foreign_key(
        "groups_created_by_fkey", "groups", "users", ["created_by"], ["id"]
    )

    # Completions logged by deleted accounts can't be kept without a logger
    op.execute("DELETE FROM completions WHERE logged_by_id IS NULL")
    op.alter_column(
        "completions", "logged_by_id", existing_type=sa.Integer(), nullable=False
    )
    op.drop_constraint(
        "completions_logged_by_id_fkey", "completions", type_="foreignkey"
    )
    op.create_foreign_key(
        "completions_user_id_fkey", "completions", "users", ["logged_by_id"], ["id"]
    )
