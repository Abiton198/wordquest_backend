import uuid
from sqlalchemy import Boolean, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def new_id() -> str:
    return str(uuid.uuid4())


class Puzzle(Base):
    __tablename__ = "puzzles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category_id: Mapped[str | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, index=True)
    difficulty: Mapped[str] = mapped_column(String(20), index=True)
    grid_size: Mapped[int] = mapped_column(Integer)
    language: Mapped[str] = mapped_column(String(12), default="en")
    generation_type: Mapped[str] = mapped_column(String(20), default="dynamic")
    grid_data: Mapped[list] = mapped_column(JSON)
    published: Mapped[bool] = mapped_column(Boolean, default=True)
    words: Mapped[list["PuzzleWord"]] = relationship(back_populates="puzzle", cascade="all, delete-orphan")


class PuzzleWord(Base):
    __tablename__ = "puzzle_words"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    puzzle_id: Mapped[str] = mapped_column(ForeignKey("puzzles.id", ondelete="CASCADE"), index=True)
    word_id: Mapped[str | None] = mapped_column(ForeignKey("words.id", ondelete="SET NULL"), nullable=True)
    answer_text: Mapped[str] = mapped_column(String(60))
    start_row: Mapped[int] = mapped_column(Integer)
    start_col: Mapped[int] = mapped_column(Integer)
    end_row: Mapped[int] = mapped_column(Integer)
    end_col: Mapped[int] = mapped_column(Integer)
    direction: Mapped[str] = mapped_column(String(20))
    puzzle: Mapped[Puzzle] = relationship(back_populates="words")
