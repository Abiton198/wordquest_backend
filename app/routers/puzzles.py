import random
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.session import get_db
from app.models.content import Word
from app.models.puzzle import Puzzle, PuzzleWord
from app.schemas.puzzle import GeneratePuzzleRequest, PuzzleRead, SelectionRequest, SelectionResponse
from app.services.puzzle_generator import (
    PlacedWord, PuzzleGenerationError, difficulty_settings, generate_puzzle,
)
from app.services.puzzle_validator import validate_selection

router = APIRouter(prefix="/puzzles", tags=["Puzzles and gameplay"])


def _create_puzzle(db: Session, words: list[Word] | list[str], payload: GeneratePuzzleRequest, generation_type: str) -> Puzzle:
    try:
        settings = difficulty_settings(payload.difficulty)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if words and isinstance(words[0], Word):
        source_words = [word.normalised_word for word in words]
        word_map = {word.normalised_word: word.id for word in words}
    else:
        source_words = list(words)
        word_map = {}
    if not source_words:
        raise HTTPException(status_code=422, detail="No approved words are available for this selection")
    # Keep puzzle sizes consistent with the selected difficulty. Randomly sample large category banks.
    min_words, max_words = settings["min_words"], settings["max_words"]
    if len(source_words) < min_words:
        raise HTTPException(status_code=422, detail=f"{payload.difficulty.title()} puzzles require at least {min_words} approved words")
    if len(source_words) > max_words:
        source_words = random.Random(payload.seed).sample(source_words, max_words)
    try:
        generated = generate_puzzle(source_words, settings["size"], seed=payload.seed)
    except (PuzzleGenerationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    puzzle = Puzzle(
        title=payload.title or f"{payload.difficulty.title()} WordQuest Puzzle",
        category_id=payload.category_id,
        difficulty=payload.difficulty.lower(),
        grid_size=generated.size,
        language=payload.language,
        generation_type=generation_type,
        grid_data=generated.grid,
        published=True,
    )
    for placed in generated.words:
        puzzle.words.append(PuzzleWord(
            word_id=word_map.get(placed.word), answer_text=placed.word,
            start_row=placed.start_row, start_col=placed.start_col,
            end_row=placed.end_row, end_col=placed.end_col,
            direction=placed.direction,
        ))
    db.add(puzzle)
    db.commit()
    db.refresh(puzzle)
    return puzzle


def _public_puzzle(puzzle: Puzzle) -> PuzzleRead:
    return PuzzleRead(
        id=puzzle.id, title=puzzle.title, difficulty=puzzle.difficulty,
        grid_size=puzzle.grid_size, grid=puzzle.grid_data,
        word_list=[item.answer_text for item in puzzle.words],
        generation_type=puzzle.generation_type,
    )


@router.post("/generate", response_model=PuzzleRead, status_code=201)
def generate_dynamic_puzzle(payload: GeneratePuzzleRequest, db: Session = Depends(get_db)):
    if payload.words:
        source: list[Word] | list[str] = payload.words
    elif payload.category_id:
        query = select(Word).where(Word.category_id == payload.category_id, Word.approved.is_(True), Word.language == payload.language)
        if payload.subcategory_id:
            query = query.where(Word.subcategory_id == payload.subcategory_id)
        source = list(db.scalars(query.order_by(Word.id)))
    else:
        raise HTTPException(status_code=422, detail="Provide either words or a category_id")
    puzzle = _create_puzzle(db, source, payload, "dynamic")
    return _public_puzzle(puzzle)


@router.post("/prepared", response_model=PuzzleRead, status_code=201)
def create_prepared_puzzle(payload: GeneratePuzzleRequest, db: Session = Depends(get_db)):
    if not payload.words:
        raise HTTPException(status_code=422, detail="Prepared puzzles must include an explicit word list")
    puzzle = _create_puzzle(db, payload.words, payload, "prepared")
    return _public_puzzle(puzzle)


@router.get("/{puzzle_id}", response_model=PuzzleRead)
def get_puzzle(puzzle_id: str, db: Session = Depends(get_db)):
    puzzle = db.scalar(select(Puzzle).options(selectinload(Puzzle.words)).where(Puzzle.id == puzzle_id, Puzzle.published.is_(True)))
    if not puzzle:
        raise HTTPException(status_code=404, detail="Puzzle not found")
    return _public_puzzle(puzzle)


@router.post("/{puzzle_id}/validate", response_model=SelectionResponse)
def validate_word_selection(puzzle_id: str, payload: SelectionRequest, db: Session = Depends(get_db)):
    puzzle = db.scalar(select(Puzzle).options(selectinload(Puzzle.words)).where(Puzzle.id == puzzle_id, Puzzle.published.is_(True)))
    if not puzzle:
        raise HTTPException(status_code=404, detail="Puzzle not found")
    for coordinate in (payload.start_row, payload.start_col, payload.end_row, payload.end_col):
        if coordinate >= puzzle.grid_size:
            raise HTTPException(status_code=422, detail="Selection coordinate is outside the puzzle grid")
    answers = [PlacedWord(
        word=item.answer_text, start_row=item.start_row, start_col=item.start_col,
        end_row=item.end_row, end_col=item.end_col, direction=item.direction,
    ) for item in puzzle.words]
    result = validate_selection(
        (payload.start_row, payload.start_col),
        (payload.end_row, payload.end_col), answers,
    )
    return SelectionResponse(
        correct=result.correct, word=result.word, status=result.status,
        message=result.message, words_found=0, total_words=len(answers),
    )
