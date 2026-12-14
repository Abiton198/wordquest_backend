"""Puzzle creation, retrieval and answer-validation API endpoints.

Dynamic puzzle generation continues to use approved WordQuest Word records.
The category lookup now includes both the legacy primary category_id and the
new many-to-many word_categories assignments, allowing one vocabulary entry to
appear in several themes without being duplicated in the words table.

Before generation, entries longer than the selected grid width are excluded.
This is important because an 8x8 Easy grid cannot contain a 12-letter answer.
"""

import random

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.db.session import get_db
from app.models.content import Word, WordCategory
from app.models.puzzle import Puzzle, PuzzleWord
from app.schemas.puzzle import (
    GeneratePuzzleRequest,
    PuzzleRead,
    SelectionRequest,
    SelectionResponse,
)
from app.services.puzzle_generator import (
    PlacedWord,
    PuzzleGenerationError,
    difficulty_settings,
    generate_puzzle,
    normalise_word,
)
from app.services.puzzle_validator import validate_selection

router = APIRouter(prefix="/puzzles", tags=["Puzzles and gameplay"])


def _create_puzzle(
    db: Session,
    words: list[Word] | list[str],
    payload: GeneratePuzzleRequest,
    generation_type: str,
) -> Puzzle:
    """Generate a grid, persist its answers and return the database object.

    Args:
        db: Active SQLAlchemy session used for all database operations.
        words: Either approved Word model objects or an explicit list of strings.
        payload: Requested category, language, difficulty, title and random seed.
        generation_type: Label distinguishing dynamic and prepared puzzles.

    Returns:
        Persisted Puzzle with its placed answer records.

    Raises:
        HTTPException: If difficulty is invalid, too few usable words exist,
            or the deterministic generator cannot place the selected answers.

    Design notes:
        The selected difficulty determines the grid dimensions and minimum /
        maximum answer count. Words longer than the grid width are removed
        before checking the minimum. This prevents impossible placements and
        makes imported 9–16-letter vocabulary available to larger grids only.
    """
    try:
        settings = difficulty_settings(payload.difficulty)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    grid_size = settings["size"]
    word_map: dict[str, str] = {}
    source_words: list[str] = []

    if words and isinstance(words[0], Word):
        # Use the canonical A-Z form already stored in the database. The map
        # preserves the source Word ID so PuzzleWord can reference the library.
        for word_record in words:
            answer = word_record.normalised_word
            if answer and len(answer) <= grid_size:
                source_words.append(answer)
                word_map[answer] = word_record.id
    else:
        # Explicit/prepared word lists are normalised with the same function as
        # the vocabulary importer, then checked against the grid dimensions.
        for value in words:
            try:
                answer = normalise_word(value)
            except ValueError:
                continue
            if answer and len(answer) <= grid_size:
                source_words.append(answer)

    # Remove repeated answers while preserving input order. This protects the
    # generator from duplicate source rows and duplicate explicit submissions.
    source_words = list(dict.fromkeys(source_words))
    if not source_words:
        raise HTTPException(
            status_code=422,
            detail="No suitable words fit this puzzle size and selection.",
        )

    min_words, max_words = settings["min_words"], settings["max_words"]
    if len(source_words) < min_words:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{payload.difficulty.title()} puzzles require at least {min_words} "
                f"approved words that fit the {grid_size}x{grid_size} grid; "
                f"only {len(source_words)} are available."
            ),
        )

    # Large category banks are sampled to the configured puzzle word count.
    if len(source_words) > max_words:
        source_words = random.Random(payload.seed).sample(source_words, max_words)

    try:
        generated = generate_puzzle(source_words, grid_size, seed=payload.seed)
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
        puzzle.words.append(
            PuzzleWord(
                word_id=word_map.get(placed.word),
                answer_text=placed.word,
                start_row=placed.start_row,
                start_col=placed.start_col,
                end_row=placed.end_row,
                end_col=placed.end_col,
                direction=placed.direction,
            )
        )

    db.add(puzzle)
    db.commit()
    db.refresh(puzzle)
    return puzzle


def _public_puzzle(puzzle: Puzzle) -> PuzzleRead:
    """Convert the persisted puzzle model to the public API response schema."""
    return PuzzleRead(
        id=puzzle.id,
        title=puzzle.title,
        difficulty=puzzle.difficulty,
        grid_size=puzzle.grid_size,
        grid=puzzle.grid_data,
        word_list=[item.answer_text for item in puzzle.words],
        generation_type=puzzle.generation_type,
    )


@router.post("/generate", response_model=PuzzleRead, status_code=201)
def generate_dynamic_puzzle(
    payload: GeneratePuzzleRequest,
    db: Session = Depends(get_db),
):
    """Generate a puzzle from an existing category or explicit word list.

    Category selection searches both Word.category_id (the legacy primary
    category) and WordCategory (additional topic assignments). ``distinct``
    prevents duplicate ORM rows when a word matches both paths.
    """
    if payload.words:
        source: list[Word] | list[str] = payload.words
    elif payload.category_id:
        query = (
            select(Word)
            .outerjoin(WordCategory, WordCategory.word_id == Word.id)
            .where(
                or_(
                    Word.category_id == payload.category_id,
                    WordCategory.category_id == payload.category_id,
                ),
                Word.approved.is_(True),
                Word.language == payload.language,
            )
        )
        if payload.subcategory_id:
            query = query.where(Word.subcategory_id == payload.subcategory_id)
        source = list(db.scalars(query.distinct().order_by(Word.normalised_word)))
    else:
        raise HTTPException(
            status_code=422,
            detail="Provide either words or a category_id",
        )

    puzzle = _create_puzzle(db, source, payload, "dynamic")
    return _public_puzzle(puzzle)


@router.post("/prepared", response_model=PuzzleRead, status_code=201)
def create_prepared_puzzle(
    payload: GeneratePuzzleRequest,
    db: Session = Depends(get_db),
):
    """Create a prepared puzzle from an explicit list supplied by an editor."""
    if not payload.words:
        raise HTTPException(
            status_code=422,
            detail="Prepared puzzles must include an explicit word list",
        )
    puzzle = _create_puzzle(db, payload.words, payload, "prepared")
    return _public_puzzle(puzzle)


@router.get("/{puzzle_id}", response_model=PuzzleRead)
def get_puzzle(puzzle_id: str, db: Session = Depends(get_db)):
    """Retrieve a published puzzle and eagerly load its answer coordinates."""
    puzzle = db.scalar(
        select(Puzzle)
        .options(selectinload(Puzzle.words))
        .where(Puzzle.id == puzzle_id, Puzzle.published.is_(True))
    )
    if not puzzle:
        raise HTTPException(status_code=404, detail="Puzzle not found")
    return _public_puzzle(puzzle)


@router.post("/{puzzle_id}/validate", response_model=SelectionResponse)
def validate_word_selection(
    puzzle_id: str,
    payload: SelectionRequest,
    db: Session = Depends(get_db),
):
    """Validate a player's start/end coordinates against stored answers.

    Coordinates are first checked against the grid bounds. The validator then
    compares the selected line with the stored answer paths in all supported
    directions. Progress persistence is intentionally outside this endpoint's
    current scope; words_found remains the existing response behaviour.
    """
    puzzle = db.scalar(
        select(Puzzle)
        .options(selectinload(Puzzle.words))
        .where(Puzzle.id == puzzle_id, Puzzle.published.is_(True))
    )
    if not puzzle:
        raise HTTPException(status_code=404, detail="Puzzle not found")

    for coordinate in (
        payload.start_row,
        payload.start_col,
        payload.end_row,
        payload.end_col,
    ):
        if coordinate >= puzzle.grid_size:
            raise HTTPException(
                status_code=422,
                detail="Selection coordinate is outside the puzzle grid",
            )

    answers = [
        PlacedWord(
            word=item.answer_text,
            start_row=item.start_row,
            start_col=item.start_col,
            end_row=item.end_row,
            end_col=item.end_col,
            direction=item.direction,
        )
        for item in puzzle.words
    ]
    result = validate_selection(
        (payload.start_row, payload.start_col),
        (payload.end_row, payload.end_col),
        answers,
    )
    return SelectionResponse(
        correct=result.correct,
        word=result.word,
        status=result.status,
        message=result.message,
        words_found=0,
        total_words=len(answers),
    )
