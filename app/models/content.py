"""Database models for WordQuest's vocabulary and category catalogue.

The original WordQuest schema stored one primary category directly on each
Word. That column is deliberately retained for backwards compatibility with
existing API code and existing database records. The WordCategory association
model adds many-to-many category membership without duplicating a vocabulary
entry or its definition.

The extra source and quality fields preserve the provenance and filtering
signals used when importing third-party vocabulary datasets. They are nullable
so existing records and manually-created words remain valid.
"""

import uuid
from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def new_id() -> str:
    """Return a UUID string suitable for a WordQuest primary key.

    Returns:
        A globally unique UUID represented as a 36-character string.
    """
    return str(uuid.uuid4())


class Category(Base):
    """A top-level puzzle theme such as Science, Nature or Sports."""

    __tablename__ = "categories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    icon: Mapped[str | None] = mapped_column(String(80), nullable=True)
    language: Mapped[str] = mapped_column(String(12), default="en")
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Existing relationships remain unchanged. word_category_links exposes the
    # additional category assignments created by the new association table.
    subcategories: Mapped[list["Subcategory"]] = relationship(
        back_populates="category", cascade="all, delete-orphan"
    )
    words: Mapped[list["Word"]] = relationship(back_populates="category")
    word_category_links: Mapped[list["WordCategory"]] = relationship(
        back_populates="category", cascade="all, delete-orphan"
    )


class Subcategory(Base):
    """A more specific grouping belonging to one top-level category."""

    __tablename__ = "subcategories"
    __table_args__ = (
        UniqueConstraint("category_id", "slug", name="uq_subcategory_category_slug"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    category_id: Mapped[str] = mapped_column(
        ForeignKey("categories.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    slug: Mapped[str] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    category: Mapped[Category] = relationship(back_populates="subcategories")
    words: Mapped[list["Word"]] = relationship(back_populates="subcategory")


class Word(Base):
    """A reusable vocabulary entry with optional definition and game clues.

    ``category_id`` remains the primary/legacy category assignment. Additional
    category memberships are stored in ``word_categories`` through
    ``category_links``. The uniqueness rule on normalised_word + language is
    intentionally preserved so a word is stored once per language.
    """

    __tablename__ = "words"
    __table_args__ = (
        UniqueConstraint("normalised_word", "language", name="uq_word_language"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    category_id: Mapped[str] = mapped_column(
        ForeignKey("categories.id", ondelete="RESTRICT"), index=True
    )
    subcategory_id: Mapped[str | None] = mapped_column(
        ForeignKey("subcategories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    word: Mapped[str] = mapped_column(String(60))
    normalised_word: Mapped[str] = mapped_column(String(60), index=True)
    definition: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str] = mapped_column(String(12), default="en")
    difficulty: Mapped[str] = mapped_column(String(20), default="medium")
    approved: Mapped[bool] = mapped_column(Boolean, default=True)

    # Optional dataset metadata. These fields are nullable because the 40
    # existing starter words do not have third-party source metadata.
    clue: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_license: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    familiarity_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    game_suitability: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_rating: Mapped[str | None] = mapped_column(String(8), nullable=True)
    kid_appropriate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sensitivity: Mapped[int | None] = mapped_column(Integer, nullable=True)

    category: Mapped[Category] = relationship(back_populates="words")
    subcategory: Mapped[Subcategory | None] = relationship(back_populates="words")
    category_links: Mapped[list["WordCategory"]] = relationship(
        back_populates="word", cascade="all, delete-orphan"
    )


class WordCategory(Base):
    """Association linking one vocabulary entry to an additional category.

    A composite primary key prevents duplicate assignments. The association
    is an ORM model rather than a bare Table so import and admin workflows can
    create and inspect assignments using normal SQLAlchemy objects.
    """

    __tablename__ = "word_categories"

    category_id: Mapped[str] = mapped_column(
        ForeignKey("categories.id", ondelete="CASCADE"), primary_key=True
    )
    word_id: Mapped[str] = mapped_column(
        ForeignKey("words.id", ondelete="CASCADE"), primary_key=True
    )

    category: Mapped[Category] = relationship(back_populates="word_category_links")
    word: Mapped[Word] = relationship(back_populates="category_links")
