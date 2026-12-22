"""Add persistent access-code attempt tracking.

Revision ID: d7b2e4a91c60
Revises: c4a8d91e62bf

Tracks failed access-code attempts using a keyed identifier.
Raw IP addresses and plaintext access codes are not stored.
"""

from alembic import op
import sqlalchemy as sa


revision = "d7b2e4a91c60"
down_revision = "c4a8d91e62bf"
branch_labels = None
depends_on = None


def upgrade():
    """Create persistent access-code rate-limit tracking."""

    op.create_table(
        "access_code_attempts",

        sa.Column(
            "id",
            sa.String(length=36),
            nullable=False,
        ),

        sa.Column(
            "attempt_key",
            sa.String(length=64),
            nullable=False,
        ),

        sa.Column(
            "failed_attempts",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),

        sa.Column(
            "window_started_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.Column(
            "last_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.Column(
            "locked_until",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.CheckConstraint(
            "failed_attempts >= 0",
            name="ck_access_code_attempts_nonnegative",
        ),

        sa.PrimaryKeyConstraint("id"),

        sa.UniqueConstraint(
            "attempt_key",
            name="uq_access_code_attempts_attempt_key",
        ),
    )

    op.create_index(
        "ix_access_code_attempts_locked_until",
        "access_code_attempts",
        ["locked_until"],
        unique=False,
    )


def downgrade():
    """Remove persistent access-code attempt tracking."""

    op.drop_index(
        "ix_access_code_attempts_locked_until",
        table_name="access_code_attempts",
    )

    op.drop_table("access_code_attempts")
