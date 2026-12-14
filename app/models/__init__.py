"""Central model exports used by Alembic and application startup.

Importing the models here ensures SQLAlchemy registers every table—including
WordCategory—on the shared declarative metadata before Alembic inspects it.
"""

from app.models.content import Category, Subcategory, Word, WordCategory
from app.models.puzzle import Puzzle, PuzzleWord

__all__ = [
    "Category",
    "Subcategory",
    "Word",
    "WordCategory",
    "Puzzle",
    "PuzzleWord",
]
