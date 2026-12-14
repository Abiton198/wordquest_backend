"""Add reusable word-category links and Linguabase provenance fields.

Revision ID: a91d4e6c2f10
Revises: f528c643e687

This migration is additive. It does not delete or rewrite existing vocabulary,
categories, puzzles, puzzle answers, or IDs. Existing Word.category_id values
are copied into the new association table so every current word immediately
has an explicit category link after migration.
"""

from alembic import op
import sqlalchemy as sa


revision = "a91d4e6c2f10"
down_revision = "f528c643e687"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add optional vocabulary metadata and backfill category assignments."""
    op.add_column("words", sa.Column("clue", sa.Text(), nullable=True))
    op.add_column("words", sa.Column("source_name", sa.String(length=100), nullable=True))
    op.add_column("words", sa.Column("source_version", sa.String(length=40), nullable=True))
    op.add_column("words", sa.Column("source_license", sa.String(length=80), nullable=True))
    op.add_column("words", sa.Column("source_url", sa.String(length=500), nullable=True))
    op.add_column("words", sa.Column("familiarity_score", sa.Float(), nullable=True))
    op.add_column("words", sa.Column("game_suitability", sa.Integer(), nullable=True))
    op.add_column("words", sa.Column("content_rating", sa.String(length=8), nullable=True))
    op.add_column("words", sa.Column("kid_appropriate", sa.Integer(), nullable=True))
    op.add_column("words", sa.Column("sensitivity", sa.Integer(), nullable=True))

    op.create_table(
        "word_categories",
        sa.Column("category_id", sa.String(length=36), nullable=False),
        sa.Column("word_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["word_id"], ["words.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("category_id", "word_id"),
    )
    op.create_index(
        "ix_word_categories_word_id", "word_categories", ["word_id"], unique=False
    )

    # Preserve every existing primary category as an explicit association.
    # This SQL works on both PostgreSQL (Neon) and SQLite (local development).
    op.execute(
        sa.text(
            "INSERT INTO word_categories (category_id, word_id) "
            "SELECT category_id, id FROM words"
        )
    )


def downgrade() -> None:
    """Remove only the structures introduced by this migration.

    Downgrading discards imported source metadata and additional category links.
    The original primary category_id column and all original word records stay.
    """
    op.drop_index("ix_word_categories_word_id", table_name="word_categories")
    op.drop_table("word_categories")

    for column_name in (
        "sensitivity",
        "kid_appropriate",
        "content_rating",
        "game_suitability",
        "familiarity_score",
        "source_url",
        "source_license",
        "source_version",
        "source_name",
        "clue",
    ):
        op.drop_column("words", column_name)
