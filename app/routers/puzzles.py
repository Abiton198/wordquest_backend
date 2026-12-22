
"""Puzzle creation, retrieval, validation and metered gameplay.

This router supports:
- Dynamic puzzles generated from approved vocabulary.
- Prepared puzzles generated from explicit word lists.
- Five free puzzle plays per registered device.
- Token-funded puzzle plays after free plays are exhausted.
- Two puzzle credits per purchased token, using application settings.
- Idempotency protection against duplicate puzzle creation and charging.
- Atomic database transactions for puzzle creation and play accounting.

IMPORTANT:
Puzzle creation and its associated usage accounting are committed together.
The internal _create_puzzle() function therefore uses flush(), never commit().
"""

import hashlib
import json
import random

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.db.session import get_db
from app.models.content import Word, WordCategory
from app.models.puzzle import Puzzle, PuzzleWord
from app.models.player import (
    AccessCode,
    DeviceAccessGrant,
    PlayerAccount,
    PlayerDevice,
    PuzzlePlay,
    TokenTransaction,
    TokenWallet,
)
from app.services.access_codes import as_utc, code_is_usable
from app.schemas.puzzle import (
    GeneratePuzzleRequest,
    PuzzleRead,
    SelectionRequest,
    SelectionResponse,
)
from app.services.firebase_auth import verify_firebase_id_token
from app.services.player_auth import get_device
from app.services.puzzle_generator import (
    PlacedWord,
    PuzzleGenerationError,
    difficulty_settings,
    generate_puzzle,
    normalise_word,
)
from app.services.puzzle_validator import validate_selection

router = APIRouter(prefix="/puzzles", tags=["Puzzles and gameplay"])


def _request_hash(
    payload: GeneratePuzzleRequest,
    generation_type: str,
) -> str:
    """Create a stable fingerprint of a puzzle-generation request.

    The fingerprint prevents a client from reusing an idempotency key for a
    different puzzle request.

    Args:
        payload: Validated puzzle-generation request.
        generation_type: Either 'dynamic' or 'prepared'.

    Returns:
        SHA-256 hexadecimal digest of the canonical request representation.
    """
    request_data = {
        "generation_type": generation_type,
        "payload": payload.model_dump(mode="json"),
    }

    canonical = json.dumps(
        request_data,
        sort_keys=True,
        separators=(",", ":"),
    )

    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _public_puzzle(puzzle: Puzzle) -> PuzzleRead:
    """Convert a persisted puzzle model into the public response schema."""
    return PuzzleRead(
        id=puzzle.id,
        title=puzzle.title,
        difficulty=puzzle.difficulty,
        grid_size=puzzle.grid_size,
        grid=puzzle.grid_data,
        word_list=[item.answer_text for item in puzzle.words],
        generation_type=puzzle.generation_type,
    )


def _create_puzzle(
    db: Session,
    words: list[Word] | list[str],
    payload: GeneratePuzzleRequest,
    generation_type: str,
) -> Puzzle:
    """Generate and add a puzzle to the current database transaction.

    This function deliberately does not commit. The calling metered endpoint
    must commit the puzzle, usage counter, wallet changes and PuzzlePlay record
    together.

    Args:
        db: Active SQLAlchemy database session.
        words: Approved Word records or an explicit list of word strings.
        payload: Validated puzzle-generation request.
        generation_type: 'dynamic' or 'prepared'.

    Returns:
        A flushed Puzzle model with its answer records.

    Raises:
        HTTPException: If difficulty, vocabulary quantity or generation fails.
    """
    try:
        generation_settings = difficulty_settings(payload.difficulty)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    grid_size = generation_settings["size"]
    word_map: dict[str, str] = {}
    source_words: list[str] = []

    if words and isinstance(words[0], Word):
        for word_record in words:
            answer = word_record.normalised_word

            if answer and len(answer) <= grid_size:
                source_words.append(answer)
                word_map[answer] = word_record.id
    else:
        for value in words:
            try:
                answer = normalise_word(value)
            except ValueError:
                continue

            if answer and len(answer) <= grid_size:
                source_words.append(answer)

    # Preserve order while removing duplicate vocabulary entries.
    source_words = list(dict.fromkeys(source_words))

    if not source_words:
        raise HTTPException(
            status_code=422,
            detail="No suitable words fit this puzzle size and selection.",
        )

    min_words = generation_settings["min_words"]
    max_words = generation_settings["max_words"]

    if len(source_words) < min_words:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{payload.difficulty.title()} puzzles require at least "
                f"{min_words} approved words that fit the "
                f"{grid_size}x{grid_size} grid; "
                f"only {len(source_words)} are available."
            ),
        )

    if len(source_words) > max_words:
        source_words = random.Random(payload.seed).sample(
            source_words,
            max_words,
        )

    try:
        generated = generate_puzzle(
            source_words,
            grid_size,
            seed=payload.seed,
        )
    except (PuzzleGenerationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    puzzle = Puzzle(
        title=payload.title or (
            f"{payload.difficulty.title()} WordQuest Puzzle"
        ),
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

    # Flush assigns database-generated values and writes pending records
    # without committing. The metering operation commits everything later.
    db.flush()

    return puzzle


def _get_or_create_wallet(
    db: Session,
    player: PlayerAccount,
) -> TokenWallet:
    """Retrieve and lock a player's wallet, creating it when necessary.

    The row lock prevents concurrent puzzle-start requests from spending the
    same token or puzzle credit.

    Args:
        db: Active SQLAlchemy session.
        player: Verified WordQuest player account.

    Returns:
        The locked wallet model. The caller is responsible for committing.
    """
    wallet = db.scalar(
        select(TokenWallet)
        .where(TokenWallet.player_id == player.id)
        .with_for_update()
    )

    if wallet is None:
        wallet = TokenWallet(
            player_id=player.id,
            balance=0,
            puzzle_credits_remaining=0,
        )
        db.add(wallet)
        db.flush()

    return wallet


def _get_optional_firebase_player(
    db: Session,
    authorization: str | None,
    device: PlayerDevice,
) -> PlayerAccount:
    """Verify Firebase identity and confirm that it owns the device.

    This check is only required after the device has exhausted its free plays.

    Args:
        db: Active SQLAlchemy session.
        authorization: Optional HTTP Authorization header.
        device: Locked device record.

    Returns:
        The matching WordQuest player account.

    Raises:
        HTTPException: If sign-in is missing, invalid or linked to another
            WordQuest account.
    """
    if not device.player_id:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=(
                "Your five free puzzle plays have been used. "
                "Sign in or create an account to continue."
            ),
        )

    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in is required before using purchased puzzle tokens.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    scheme, separator, token = authorization.partition(" ")

    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A valid Firebase Bearer token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    claims = verify_firebase_id_token(token.strip())

    player = db.scalar(
        select(PlayerAccount).where(
            PlayerAccount.firebase_uid == claims["uid"]
        )
    )

    if player is None or str(player.id) != str(device.player_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This device is not linked to the signed-in account.",
        )

    return player


def _metered_create(
    *,
    db: Session,
    device_id: str,
    payload: GeneratePuzzleRequest,
    source: list[Word] | list[str],
    generation_type: str,
    idempotency_key: str,
    authorization: str | None,
) -> PuzzleRead:
    """Create one puzzle and atomically account for its usage.

    Transaction sequence:
    1. Lock the device row.
    2. Check whether this idempotency key was already used.
    3. Determine whether the play is free or token-funded.
    4. Generate the puzzle.
    5. Update the free-play counter or wallet.
    6. Add the PuzzlePlay history record.
    7. Commit all changes together.

    A failed generation or failed database operation rolls back all changes.

    Args:
        db: Active SQLAlchemy session.
        device_id: Server-issued device record ID.
        payload: Validated generation request.
        source: Vocabulary records or explicit words.
        generation_type: 'dynamic' or 'prepared'.
        idempotency_key: Unique client-generated key reused for retries.
        authorization: Optional Firebase Bearer token.

    Returns:
        Public puzzle response.

    Raises:
        HTTPException: For exhausted access, invalid authentication,
            conflicting idempotency keys, insufficient tokens or generation
            failures.
    """
    request_fingerprint = _request_hash(payload, generation_type)

    try:
        # Locking the device serialises concurrent starts from this device.
        device = db.scalar(
            select(PlayerDevice)
            .where(PlayerDevice.id == device_id)
            .with_for_update()
        )

        if device is None:
            raise HTTPException(
                status_code=401,
                detail="Device registration is no longer valid.",
            )

        # A retry must return the original puzzle without another deduction.
        existing_play = db.scalar(
            select(PuzzlePlay).where(
                PuzzlePlay.idempotency_key == idempotency_key
            )
        )

        if existing_play is not None:
            if (
                str(existing_play.device_id) != str(device.id)
                or existing_play.request_hash != request_fingerprint
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "This idempotency key was already used for a "
                        "different puzzle request."
                    ),
                )

            existing_puzzle = db.scalar(
                select(Puzzle)
                .options(selectinload(Puzzle.words))
                .where(
                    Puzzle.id == existing_play.puzzle_id,
                    Puzzle.published.is_(True),
                )
            )

            if existing_puzzle is None:
                raise HTTPException(
                    status_code=409,
                    detail="The original puzzle for this retry no longer exists.",
                )

            return _public_puzzle(existing_puzzle)

        free_limit = settings.free_puzzle_plays
        remaining_free = max(
            free_limit - device.free_plays_used,
            0,
        )

        player = None
        wallet = None
        access_code = None
        access_type = "free"

        if remaining_free > 0:
            # Guest and linked devices can use their remaining free plays.
            device.free_plays_used += 1

        else:
            # An activated access code takes priority over the device
            # owner's personal wallet. This allows guest devices to play
            # using a code without signing in.
            grant = db.scalar(
                select(DeviceAccessGrant)
                .where(
                    DeviceAccessGrant.device_id == device.id,
                    DeviceAccessGrant.is_active.is_(True),
                )
                .with_for_update()
            )

            access_code = None

            if grant is not None:
                access_code = db.scalar(
                    select(AccessCode)
                    .where(AccessCode.id == grant.access_code_id)
                    .with_for_update()
                )

                # A broken, expired, revoked or inactive grant must never
                # silently fall through to the player's personal wallet.
                if access_code is None or not code_is_usable(access_code):
                    grant.is_active = False
                    db.commit()
                    raise HTTPException(
                        status_code=status.HTTP_402_PAYMENT_REQUIRED,
                        detail=(
                            "Your activated access code is no longer valid. "
                            "Activate another code or sign in to use your wallet."
                        ),
                    )

                player = db.scalar(
                    select(PlayerAccount).where(
                        PlayerAccount.id == access_code.owner_player_id
                    )
                )

                if player is None:
                    grant.is_active = False
                    db.commit()
                    raise HTTPException(
                        status_code=status.HTTP_402_PAYMENT_REQUIRED,
                        detail="The access-code owner account is unavailable.",
                    )

                from datetime import datetime, timezone

                grant.last_used_at = datetime.now(timezone.utc)

                if access_code.mode == "prepaid":
                    if access_code.remaining_credits < 1:
                        grant.is_active = False
                        db.commit()
                        raise HTTPException(
                            status_code=status.HTTP_402_PAYMENT_REQUIRED,
                            detail=(
                                "This prepaid access code has no credits "
                                "remaining. Activate another code to continue."
                            ),
                        )

                    # The credits were reserved from the owner's wallet
                    # when this prepaid code was created.
                    access_code.remaining_credits -= 1
                    access_code.used_credits += 1
                    access_type = "code_prepaid"

                elif access_code.mode == "shared_wallet":
                    # Shared-wallet codes use the owner's normal wallet.
                    wallet = _get_or_create_wallet(db, player)
                    puzzles_per_token = settings.puzzles_per_token

                    if puzzles_per_token < 1:
                        raise HTTPException(
                            status_code=500,
                            detail="Puzzle token configuration is invalid.",
                        )

                    if wallet.puzzle_credits_remaining > 0:
                        wallet.puzzle_credits_remaining -= 1

                    elif wallet.balance > 0:
                        wallet.balance -= 1
                        wallet.puzzle_credits_remaining = puzzles_per_token - 1

                        db.add(
                            TokenTransaction(
                                player_id=player.id,
                                wallet_id=wallet.id,
                                amount=-1,
                                transaction_type="puzzle_play",
                                description=(
                                    "One token exchanged for "
                                    f"{puzzles_per_token} puzzle plays "
                                    "through a shared access code"
                                ),
                                idempotency_key=(
                                    f"puzzle-play:{idempotency_key}"
                                ),
                                metadata_json={
                                    "puzzles_per_token": puzzles_per_token,
                                    "access_code_id": access_code.id,
                                    "puzzle_id_pending": True,
                                },
                            )
                        )

                    else:
                        raise HTTPException(
                            status_code=status.HTTP_402_PAYMENT_REQUIRED,
                            detail=(
                                "The shared wallet has no puzzle credits "
                                "or tokens remaining."
                            ),
                        )

                    access_code.used_credits += 1
                    access_type = "code_wallet"

                else:
                    raise HTTPException(
                        status_code=500,
                        detail="The access-code mode is invalid.",
                    )

            else:
                # No activated code: retain the original authenticated
                # personal-wallet payment flow.
                player = _get_optional_firebase_player(
                    db,
                    authorization,
                    device,
                )

                wallet = _get_or_create_wallet(db, player)
                puzzles_per_token = settings.puzzles_per_token

                if puzzles_per_token < 1:
                    raise HTTPException(
                        status_code=500,
                        detail="Puzzle token configuration is invalid.",
                    )

                if wallet.puzzle_credits_remaining > 0:
                    wallet.puzzle_credits_remaining -= 1

                elif wallet.balance > 0:
                    wallet.balance -= 1
                    wallet.puzzle_credits_remaining = puzzles_per_token - 1

                    db.add(
                        TokenTransaction(
                            player_id=player.id,
                            wallet_id=wallet.id,
                            amount=-1,
                            transaction_type="puzzle_play",
                            description=(
                                "One token exchanged for "
                                f"{puzzles_per_token} puzzle plays"
                            ),
                            idempotency_key=f"puzzle-play:{idempotency_key}",
                            metadata_json={
                                "puzzles_per_token": puzzles_per_token,
                                "puzzle_id_pending": True,
                            },
                        )
                    )

                else:
                    raise HTTPException(
                        status_code=status.HTTP_402_PAYMENT_REQUIRED,
                        detail=(
                            "You have no puzzle credits or tokens remaining. "
                            "Purchase tokens to continue playing."
                        ),
                    )

                access_type = "token"

        # Generate only after access has been confirmed. _create_puzzle()
        # flushes but does not commit, preserving transaction atomicity.
        puzzle = _create_puzzle(
            db,
            source,
            payload,
            generation_type,
        )

        # Store the actual puzzle ID in the token transaction metadata.
        if access_type in ("token", "code_wallet") and wallet is not None:
            transaction = db.scalar(
                select(TokenTransaction).where(
                    TokenTransaction.idempotency_key
                    == f"puzzle-play:{idempotency_key}"
                )
            )

            if transaction is not None:
                transaction.metadata_json = {
                    "puzzles_per_token": settings.puzzles_per_token,
                    "puzzle_id": puzzle.id,
                    "access_code_id": (
                        access_code.id if access_code is not None else None
                    ),
                }

        db.add(
            PuzzlePlay(
                puzzle_id=puzzle.id,
                player_id=player.id if player else device.player_id,
                device_id=device.id,
                access_type=access_type,
                access_code_id=(
                    access_code.id if access_code is not None else None
                ),
                idempotency_key=idempotency_key,
                request_hash=request_fingerprint,
            )
        )

        # Update activity timestamp for the device.
        from datetime import datetime, timezone

        device.last_seen_at = datetime.now(timezone.utc)

        # One commit for puzzle, usage, wallet, ledger and history.
        db.commit()

        # Refresh ensures generated/default fields are available.
        db.refresh(puzzle)

        return _public_puzzle(puzzle)

    except HTTPException:
        db.rollback()
        raise

    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "This puzzle request may already have been processed. "
                "Retry using the same idempotency key."
            ),
        ) from exc

    except Exception:
        db.rollback()
        raise


def _get_dynamic_source(
    db: Session,
    payload: GeneratePuzzleRequest,
) -> list[Word] | list[str]:
    """Resolve dynamic puzzle vocabulary from the approved word library.

    Explicit words take precedence when supplied. Otherwise, approved words
    are retrieved using the selected primary or additional category link.

    Args:
        db: Active SQLAlchemy session.
        payload: Puzzle request containing words or category filters.

    Returns:
        A list of explicit strings or approved Word records.

    Raises:
        HTTPException: If neither words nor category_id is provided.
    """
    if payload.words:
        return payload.words

    if not payload.category_id:
        raise HTTPException(
            status_code=422,
            detail="Provide either words or a category_id.",
        )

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
        query = query.where(
            Word.subcategory_id == payload.subcategory_id
        )

    return list(
        db.scalars(
            query.distinct().order_by(Word.normalised_word)
        )
    )


@router.post(
    "/generate",
    response_model=PuzzleRead,
    status_code=status.HTTP_201_CREATED,
)
def generate_dynamic_puzzle(
    payload: GeneratePuzzleRequest,
    idempotency_key: str = Header(
        ...,
        alias="Idempotency-Key",
        min_length=16,
        max_length=100,
    ),
    authorization: str | None = Header(
        default=None,
        alias="Authorization",
    ),
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Generate a metered puzzle using approved category vocabulary.

    Required headers:
        X-Device-Token: Server-issued device credential.
        Idempotency-Key: Unique key for this puzzle-start action.

    Authorization:
        Firebase Bearer token is required only after free plays are exhausted.
    """
    source = _get_dynamic_source(db, payload)

    return _metered_create(
        db=db,
        device_id=device.id,
        payload=payload,
        source=source,
        generation_type="dynamic",
        idempotency_key=idempotency_key,
        authorization=authorization,
    )


@router.post(
    "/prepared",
    response_model=PuzzleRead,
    status_code=status.HTTP_201_CREATED,
)
def create_prepared_puzzle(
    payload: GeneratePuzzleRequest,
    idempotency_key: str = Header(
        ...,
        alias="Idempotency-Key",
        min_length=16,
        max_length=100,
    ),
    authorization: str | None = Header(
        default=None,
        alias="Authorization",
    ),
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Create a metered prepared puzzle from an explicit word list.

    This endpoint uses the same access rules and atomic accounting as dynamic
    generation. It is not an unmetered public route.
    """
    if not payload.words:
        raise HTTPException(
            status_code=422,
            detail="Prepared puzzles must include an explicit word list.",
        )

    return _metered_create(
        db=db,
        device_id=device.id,
        payload=payload,
        source=payload.words,
        generation_type="prepared",
        idempotency_key=idempotency_key,
        authorization=authorization,
    )


@router.get("/{puzzle_id}", response_model=PuzzleRead)
def get_puzzle(
    puzzle_id: str,
    db: Session = Depends(get_db),
):
    """Retrieve a published puzzle and eagerly load its answer records."""
    puzzle = db.scalar(
        select(Puzzle)
        .options(selectinload(Puzzle.words))
        .where(
            Puzzle.id == puzzle_id,
            Puzzle.published.is_(True),
        )
    )

    if not puzzle:
        raise HTTPException(
            status_code=404,
            detail="Puzzle not found.",
        )

    return _public_puzzle(puzzle)


@router.post(
    "/{puzzle_id}/validate",
    response_model=SelectionResponse,
)
def validate_word_selection(
    puzzle_id: str,
    payload: SelectionRequest,
    db: Session = Depends(get_db),
):
    """Validate selected grid coordinates against stored answer paths.

    This endpoint does not deduct tokens. A player pays when a new puzzle is
    successfully started, not when individual words are selected or checked.

    Args:
        puzzle_id: ID of the published puzzle.
        payload: Starting and ending grid coordinates.
        db: Active SQLAlchemy session.

    Returns:
        Selection correctness, matched word and puzzle word-count information.
    """
    puzzle = db.scalar(
        select(Puzzle)
        .options(selectinload(Puzzle.words))
        .where(
            Puzzle.id == puzzle_id,
            Puzzle.published.is_(True),
        )
    )

    if not puzzle:
        raise HTTPException(
            status_code=404,
            detail="Puzzle not found.",
        )

    for coordinate in (
        payload.start_row,
        payload.start_col,
        payload.end_row,
        payload.end_col,
    ):
        if coordinate >= puzzle.grid_size:
            raise HTTPException(
                status_code=422,
                detail="Selection coordinate is outside the puzzle grid.",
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
