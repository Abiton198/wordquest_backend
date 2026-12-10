import re
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.content import Category, Word
from app.schemas.content import CategoryCreate, CategoryRead, WordCreate, WordRead
from app.services.puzzle_generator import normalise_word

router = APIRouter(prefix="/categories", tags=["Categories and words"])


@router.get("", response_model=list[CategoryRead])
def list_categories(db: Session = Depends(get_db)):
    return list(db.scalars(select(Category).where(Category.active.is_(True)).order_by(Category.name)))


@router.post("", response_model=CategoryRead, status_code=201)
def create_category(payload: CategoryCreate, db: Session = Depends(get_db)):
    category = Category(**payload.model_dump())
    db.add(category)
    try:
        db.commit()
        db.refresh(category)
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Category name or slug already exists") from exc
    return category


@router.post("/words", response_model=WordRead, status_code=201)
def create_word(payload: WordCreate, db: Session = Depends(get_db)):
    if not db.get(Category, payload.category_id):
        raise HTTPException(status_code=404, detail="Category not found")
    try:
        normalised = normalise_word(payload.word)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    word = Word(**payload.model_dump(), normalised_word=normalised)
    db.add(word)
    try:
        db.commit()
        db.refresh(word)
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="This word already exists for the selected language") from exc
    return word


@router.get("/{category_id}/words", response_model=list[WordRead])
def list_category_words(category_id: str, db: Session = Depends(get_db)):
    if not db.get(Category, category_id):
        raise HTTPException(status_code=404, detail="Category not found")
    return list(db.scalars(select(Word).where(Word.category_id == category_id, Word.approved.is_(True)).order_by(Word.word)))
