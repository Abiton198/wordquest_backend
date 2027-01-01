"""Central model exports.

Importing these models here ensures SQLAlchemy metadata includes all
application tables when Alembic loads Base.metadata.
"""

from app.models.content import Category, Subcategory, Word, WordCategory
from app.models.puzzle import Puzzle, PuzzleWord
from app.models.purchase import TokenPurchase
from app.models.player import (
    AccessCode,
    AccessCodeAttempt,
    AccessCodeEnrollment,
    DeviceAccessGrant,
    PlayerAccount,
    PlayerDevice,
    PuzzlePlay,
    PuzzleProgress,
    TokenTransaction,
    TokenWallet,
)

__all__ = [
    "Category",
    "Subcategory",
    "Word",
    "WordCategory",
    "Puzzle",
    "PuzzleWord",
    "PlayerAccount",
    "PlayerDevice",
    "TokenWallet",
    "TokenTransaction",
    "PuzzlePlay",
    "PuzzleProgress",
    "AccessCode",
    "AccessCodeAttempt",
    "AccessCodeEnrollment",
    "DeviceAccessGrant",
    "TokenPurchase",
]