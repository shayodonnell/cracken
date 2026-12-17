"""Add rate limit buckets

Revision ID: f2b7d4a9c1e6
Revises: e5a1c7b3d9f2
Create Date: 2026-12-14 22:00:00.000000

Counts requests per rate limit key, shared by all API workers.

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f2b7d4a9c1e6"
down_revision: Union[str, Sequence[str], None] = "e5a1c7b3d9f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "rate_limit_buckets",
        sa.Column("key", sa.String(length=320), nullable=False),
        sa.Column("hits", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_index(
        op.f("ix_rate_limit_buckets_expires_at"),
        "rate_limit_buckets",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(
        op.f("ix_rate_limit_buckets_expires_at"), table_name="rate_limit_buckets"
    )
    op.drop_table("rate_limit_buckets")
