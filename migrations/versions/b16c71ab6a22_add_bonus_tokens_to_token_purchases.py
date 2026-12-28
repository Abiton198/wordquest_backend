"""Add bonus tokens to token purchases.

Revision ID: b16c71ab6a22
Revises: ce8c1faf3933
"""

from alembic import op
import sqlalchemy as sa


revision = "b16c71ab6a22"
down_revision = "ce8c1faf3933"
branch_labels = None
depends_on = None


def upgrade():
    # Add the bonus-token column.
    # The server default safely handles any existing purchase records.
    op.add_column(
        "token_purchases",
        sa.Column(
            "bonus_tokens",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )

    # Add total_tokens as nullable temporarily so existing records
    # can be populated before enforcing NOT NULL.
    op.add_column(
        "token_purchases",
        sa.Column(
            "total_tokens",
            sa.Integer(),
            nullable=True,
        ),
    )

    # Existing purchases have no bonus tokens, so their total is
    # simply their original paid-token quantity.
    op.execute(
        "UPDATE token_purchases "
        "SET total_tokens = tokens + bonus_tokens"
    )

    # Enforce NOT NULL after all existing rows have been populated.
    op.alter_column(
        "token_purchases",
        "total_tokens",
        existing_type=sa.Integer(),
        nullable=False,
    )

    # Ensure bonus tokens can never be negative.
    op.create_check_constraint(
        "ck_token_purchases_bonus_tokens_nonnegative",
        "token_purchases",
        "bonus_tokens >= 0",
    )

    # Ensure total_tokens always equals paid tokens plus bonus tokens.
    op.create_check_constraint(
        "ck_token_purchases_total_tokens_consistent",
        "token_purchases",
        "total_tokens = tokens + bonus_tokens",
    )


def downgrade():
    # Remove the constraints before removing their columns.
    op.drop_constraint(
        "ck_token_purchases_total_tokens_consistent",
        "token_purchases",
        type_="check",
    )

    op.drop_constraint(
        "ck_token_purchases_bonus_tokens_nonnegative",
        "token_purchases",
        type_="check",
    )

    op.drop_column("token_purchases", "total_tokens")
    op.drop_column("token_purchases", "bonus_tokens")
