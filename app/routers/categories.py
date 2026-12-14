"""Category and vocabulary endpoints used by the WordQuest frontend.

Read operations include both legacy primary category assignments and the new
many-to-many WordCategory links. The existing create endpoints are retained
for compatibility; they are not an admin security boundary and should be
protected by authentication/role checks before public production use.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.content import Category, Word, WordCategory
from app.schemas.content import CategoryCreate, CategoryRead, WordCreate, WordRead
from app.services.puzzle_generator import normalise_word

router = APIRouter(prefix="/categories", tags=["Categories and words"])


@router.get("", response_model=list[CategoryRead])
def list_categories(db: Session = Depends(get_db)):
    """Return active categories ordered alphabetically for the game UI."""
    return list(
        db.scalars(
            select(Category)
            .where(Category.active.is_(True))
            .order_by(Category.name)
        )
    )


@router.post("", response_model=CategoryRead, status_code=201)
def create_category(payload: CategoryCreate, db: Session = Depends(get_db)):
    """Create a category, returning HTTP 409 when its name or slug is taken.

    This legacy endpoint is kept unchanged in purpose. Add authentication and
    an administrator-role dependency before allowing public access to writes.
    """
    category = Category(**payload.model_dump())
    db.add(category)
    try:
        db.commit()
        db.refresh(category)
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Category name or slug already exists",
        ) from exc
    return category


@router.post("/words", response_model=WordRead, status_code=201)
def create_word(payload: WordCreate, db: Session = Depends(get_db)):
    """Create one manually supplied vocabulary entry in its primary category."""
    if not db.get(Category, payload.category_id):
        raise HTTPException(status_code=404, detail="Category not found")

    try:
        normalised = normalise_word(payload.word)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    word = Word(**payload.model_dump(), normalised_word=normalised)
    db.add(word)
    try:
        db.flush()
        # Keep the new association table consistent for manually created words.
        db.add(WordCategory(category_id=payload.category_id, word_id=word.id))
        db.commit()
        db.refresh(word)
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This word already exists for the selected language",
        ) from exc
    return word


@router.get("/{category_id}/words", response_model=list[WordRead])
def list_category_words(category_id: str, db: Session = Depends(get_db)):
    """List approved words assigned to a category through either relationship."""
    if not db.get(Category, category_id):
        raise HTTPException(status_code=404, detail="Category not found")

    query = (
        select(Word)
        .outerjoin(WordCategory, WordCategory.word_id == Word.id)
        .where(
            or_(
                Word.category_id == category_id,
                WordCategory.category_id == category_id,
            ),
            Word.approved.is_(True),
        )
        .distinct()
        .order_by(Word.word)
    )
    return list(db.scalars(query))
