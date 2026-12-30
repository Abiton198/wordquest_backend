"""Add persistent progress tracking for started puzzles.

Revision ID: e82f4a91c6d3
Revises: b16c71ab6a22
"""

from alembic import op
import sqlalchemy as sa


revision = "e82f4a91c6d3"
down_revision = "b16c71ab6a22"
branch_labels = None
depends_on = None


def upgrade():
    # Each record belongs to one already-metered PuzzlePlay.
    # This keeps puzzle progress separate from payment accounting.
    op.create_table(
        "puzzle_progress",
        sa.Column(
            "id",
            sa.String(length=36),
            nullable=False,
        ),
        sa.Column(
            "puzzle_play_id",
            sa.String(length=36),
            nullable=False,
        ),
        sa.Column(
            "found_word_ids",
            sa.JSON(),
            nullable=False,
        ),
        sa.Column(
            "words_found",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column(
            "total_words",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "completed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.CheckConstraint(
            "words_found >= 0",
            name="ck_puzzle_progress_words_found_nonnegative",
        ),
        sa.CheckConstraint(
            "total_words > 0",
            name="ck_puzzle_progress_total_words_positive",
        ),
        sa.CheckConstraint(
            "words_found <= total_words",
            name="ck_puzzle_progress_words_found_lte_total",
        ),
        sa.ForeignKeyConstraint(
            ["puzzle_play_id"],
            ["puzzle_plays.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "puzzle_play_id",
            name="uq_puzzle_progress_puzzle_play",
        ),
    )

    # Supports efficient searches for unfinished and recently updated plays.
    op.create_index(
        "ix_puzzle_progress_completed_updated",
        "puzzle_progress",
        ["completed_at", "updated_at"],
        unique=False,
    )


def downgrade():
    # Remove the index before dropping its table.
    op.drop_index(
        "ix_puzzle_progress_completed_updated",
        table_name="puzzle_progress",
    )
    op.drop_table("puzzle_progress")
