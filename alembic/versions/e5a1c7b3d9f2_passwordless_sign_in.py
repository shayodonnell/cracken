"""Passwordless sign-in

Revision ID: e5a1c7b3d9f2
Revises: c9d3a6f1e8b2
Create Date: 2026-12-14 21:30:00.000000

Drops passwords. Adds users.apple_sub for Sign in with Apple, and
email_login_codes for one-time codes sent by email.

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e5a1c7b3d9f2"
down_revision: Union[str, Sequence[str], None] = "c9d3a6f1e8b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_column("users", "hashed_password")
    op.add_column("users", sa.Column("apple_sub", sa.String(length=255), nullable=True))
    op.create_unique_constraint("users_apple_sub_key", "users", ["apple_sub"])
    # Emails are now matched lowercase
    op.execute("UPDATE users SET email = lower(email)")

    op.create_table(
        "email_login_codes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
    )


def downgrade() -> None:
    """Downgrade schema.

    Passwords can't be restored: existing users get an empty hash and
    can't log in with a password until one is set.
    """
    op.drop_table("email_login_codes")
    op.drop_constraint("users_apple_sub_key", "users", type_="unique")
    op.drop_column("users", "apple_sub")
    op.add_column(
        "users",
        sa.Column(
            "hashed_password",
            sa.String(length=255),
            nullable=False,
            server_default="",
        ),
    )
    op.alter_column("users", "hashed_password", server_default=None)
