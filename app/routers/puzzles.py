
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
from datetime import datetime, timezone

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
    AccessCodeEnrollment,
    DeviceAccessGrant,
    PlayerAccount,
    PlayerDevice,
    PuzzlePlay,
    PuzzleProgress,
    TokenTransaction,
    TokenWallet,
)
from app.services.access_codes import as_utc, code_is_usable
from app.schemas.puzzle import (
    GeneratePuzzleRequest,
    PuzzleRead,
    PuzzleProgressRead,
    FoundPuzzleWordRead,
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

        # Option A: a device must finish its unfinished puzzle before
        # starting another. This check happens before any free-play,
        # token or access-code deduction.
        unfinished_progress = db.scalar(
            select(PuzzleProgress)
            .join(
                PuzzlePlay,
                PuzzleProgress.puzzle_play_id == PuzzlePlay.id,
            )
            .where(
                PuzzlePlay.device_id == device.id,
                PuzzleProgress.completed_at.is_(None),
            )
            .with_for_update()
        )

        if unfinished_progress is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "You already have an unfinished puzzle. "
                    "Resume and complete it before starting another."
                ),
            )

        free_limit = settings.free_puzzle_plays
        remaining_free = max(
            free_limit - device.free_plays_used,
            0,
        )

        # "player" is the account whose wallet pays for the puzzle.
        # For a Shared Wallet, this is the wallet owner.
        player = None
        wallet = None
        access_code = None
        access_type = "free"

        # Normally the person playing is the account linked to this device.
        # Shared Wallet history must continue to identify that member,
        # even though the owner's wallet pays for the puzzle.
        playing_player_id = device.player_id

        # Look for an active access-code grant before deciding whether
        # this puzzle should consume a free play.
        grant = db.scalar(
            select(DeviceAccessGrant)
            .where(
                DeviceAccessGrant.device_id == device.id,
                DeviceAccessGrant.is_active.is_(True),
            )
            .with_for_update()
        )

        granted_code = None

        if grant is not None:
            granted_code = db.scalar(
                select(AccessCode)
                .where(AccessCode.id == grant.access_code_id)
                .with_for_update()
            )

            # An invalid active grant must not silently fall through to
            # another payment source. Deactivate it and ask the player
            # to activate a valid code or use their own wallet.
            if (
                granted_code is None
                or not code_is_usable(granted_code)
            ):
                grant.is_active = False
                db.commit()
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail=(
                        "Your activated access code is no longer valid. "
                        "Activate another code or sign in to use your wallet."
                    ),
                )

        # --------------------------------------------------------
        # PRIORITY 1: Shared Wallet.
        #
        # A valid Shared Wallet grant takes precedence over free plays.
        # The member must still be registered, signed in, linked to this
        # device, and enrolled in this particular Shared Wallet.
        # --------------------------------------------------------

        if (
            granted_code is not None
            and granted_code.mode == "shared_wallet"
        ):
            member = _get_optional_firebase_player(
                db,
                authorization,
                device,
            )

            enrollment = db.scalar(
                select(AccessCodeEnrollment)
                .where(
                    AccessCodeEnrollment.access_code_id
                    == granted_code.id,
                    AccessCodeEnrollment.player_id == member.id,
                )
                .with_for_update()
            )

            if enrollment is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "Your account is not enrolled in this Shared Wallet. "
                        "Activate the code while signed in to join it."
                    ),
                )

            # The owner pays, but the enrolled member is the player.
            owner = db.scalar(
                select(PlayerAccount)
                .where(
                    PlayerAccount.id == granted_code.owner_player_id
                )
            )

            if owner is None:
                grant.is_active = False
                db.commit()
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail="The Shared Wallet owner account is unavailable.",
                )

            player = owner
            playing_player_id = member.id
            access_code = granted_code

            now = datetime.now(timezone.utc)
            grant.last_used_at = now
            enrollment.last_used_at = now

            # Lock the owner's wallet before checking or deducting credits.
            wallet = _get_or_create_wallet(db, owner)
            puzzles_per_token = settings.puzzles_per_token

            if puzzles_per_token < 1:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Puzzle token configuration is invalid.",
                )

            if wallet.puzzle_credits_remaining > 0:
                wallet.puzzle_credits_remaining -= 1

            elif wallet.balance > 0:
                wallet.balance -= 1
                wallet.puzzle_credits_remaining = puzzles_per_token - 1

                db.add(
                    TokenTransaction(
                        player_id=owner.id,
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
                            "access_code_id": granted_code.id,
                            "puzzle_id_pending": True,
                        },
                    )
                )

            else:
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail=(
                        "The Shared Wallet has no puzzle credits "
                        "or tokens remaining."
                    ),
                )

            granted_code.used_credits += 1
            access_type = "code_wallet"

        # --------------------------------------------------------
        # PRIORITY 2: Free plays.
        #
        # Free plays remain available when there is no Shared Wallet
        # grant, or when the active grant is a prepaid code.
        # --------------------------------------------------------

        elif remaining_free > 0:
            device.free_plays_used += 1
            access_type = "free"

        # --------------------------------------------------------
        # PRIORITY 3: Prepaid Access Code.
        #
        # Prepaid credits are used only after the device's free plays
        # have been exhausted.
        # --------------------------------------------------------

        elif (
            granted_code is not None
            and granted_code.mode == "prepaid"
        ):
            owner = db.scalar(
                select(PlayerAccount)
                .where(
                    PlayerAccount.id == granted_code.owner_player_id
                )
            )

            if owner is None:
                grant.is_active = False
                db.commit()
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail="The access-code owner account is unavailable.",
                )

            if granted_code.remaining_credits < 1:
                grant.is_active = False
                db.commit()
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail=(
                        "This prepaid access code has no credits "
                        "remaining. Activate another code to continue."
                    ),
                )

            # These credits were reserved from the owner's wallet
            # when the prepaid code was created.
            player = owner
            playing_player_id = owner.id
            access_code = granted_code

            grant.last_used_at = datetime.now(timezone.utc)
            granted_code.remaining_credits -= 1
            granted_code.used_credits += 1
            access_type = "code_prepaid"

        # --------------------------------------------------------
        # PRIORITY 4: Personal wallet.
        #
        # This is reached only when no usable access-code grant exists
        # and the device has exhausted its free plays.
        # --------------------------------------------------------

        elif granted_code is None:
            player = _get_optional_firebase_player(
                db,
                authorization,
                device,
            )

            wallet = _get_or_create_wallet(db, player)
            puzzles_per_token = settings.puzzles_per_token

            if puzzles_per_token < 1:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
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
                        idempotency_key=(
                            f"puzzle-play:{idempotency_key}"
                        ),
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

        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="The activated access-code mode is invalid.",
            )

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

        # Create the play history first so its ID can own the progress
        # record. Both records are committed with the puzzle and payment.
        play = PuzzlePlay(
            puzzle_id=puzzle.id,
            player_id=playing_player_id,
            device_id=device.id,
            access_type=access_type,
            access_code_id=(
                access_code.id if access_code is not None else None
            ),
            idempotency_key=idempotency_key,
            request_hash=request_fingerprint,
        )
        db.add(play)
        db.flush()

        # A new puzzle starts with zero discovered words. Its progress
        # record is linked to the already-metered play, not a new charge.
        db.add(
            PuzzleProgress(
                puzzle_play_id=play.id,
                found_word_ids=[],
                words_found=0,
                total_words=len(puzzle.words),
            )
        )

        # Update activity timestamp for the device.
        # datetime and timezone are imported at module level.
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


def _progress_response(
    puzzle: Puzzle,
    progress: PuzzleProgress,
) -> PuzzleProgressRead:
    """Build a resume response without revealing undiscovered word positions.

    The full word list remains available for gameplay, but coordinates are
    returned only for answer records whose IDs are saved as found.
    """
    found_ids = {str(value) for value in (progress.found_word_ids or [])}

    found_words = [
        FoundPuzzleWordRead(
            id=item.id,
            word=item.answer_text,
            start_row=item.start_row,
            start_col=item.start_col,
            end_row=item.end_row,
            end_col=item.end_col,
            direction=item.direction,
        )
        for item in puzzle.words
        if str(item.id) in found_ids
    ]

    return PuzzleProgressRead(
        puzzle=_public_puzzle(puzzle),
        found_words=found_words,
        words_found=len(found_ids),
        total_words=progress.total_words,
        completed=progress.completed_at is not None,
    )


@router.get(
    "/progress/active",
    response_model=PuzzleProgressRead | None,
)
def get_active_puzzle_progress(
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Return this device's unfinished puzzle, or None if there isn't one.

    This endpoint never creates a puzzle or deducts a free play, token,
    wallet credit or access-code credit.
    """
    progress = db.scalar(
        select(PuzzleProgress)
        .join(
            PuzzlePlay,
            PuzzleProgress.puzzle_play_id == PuzzlePlay.id,
        )
        .where(
            PuzzlePlay.device_id == device.id,
            PuzzleProgress.completed_at.is_(None),
        )
        .order_by(PuzzleProgress.created_at.desc())
    )

    if progress is None:
        return None

    play = db.get(PuzzlePlay, progress.puzzle_play_id)

    if play is None or str(play.device_id) != str(device.id):
        raise HTTPException(status_code=404, detail="Puzzle not found.")

    puzzle = db.scalar(
        select(Puzzle)
        .options(selectinload(Puzzle.words))
        .where(
            Puzzle.id == play.puzzle_id,
            Puzzle.published.is_(True),
        )
    )

    if puzzle is None:
        raise HTTPException(status_code=404, detail="Puzzle not found.")

    return _progress_response(puzzle, progress)


@router.get(
    "/{puzzle_id}/progress",
    response_model=PuzzleProgressRead,
)
def get_puzzle_progress(
    puzzle_id: str,
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Return saved progress for a puzzle owned by this device.

    This is a read-only resume operation. It never creates a new play
    or deducts free plays, tokens, wallet credits or access-code credits.
    """
    play = db.scalar(
        select(PuzzlePlay).where(
            PuzzlePlay.puzzle_id == puzzle_id,
            PuzzlePlay.device_id == device.id,
        )
    )

    if play is None:
        raise HTTPException(status_code=404, detail="Puzzle not found.")

    progress = db.scalar(
        select(PuzzleProgress).where(
            PuzzleProgress.puzzle_play_id == play.id,
        )
    )

    if progress is None:
        raise HTTPException(
            status_code=404,
            detail="Saved progress was not found for this puzzle.",
        )

    puzzle = db.scalar(
        select(Puzzle)
        .options(selectinload(Puzzle.words))
        .where(
            Puzzle.id == puzzle_id,
            Puzzle.published.is_(True),
        )
    )

    if puzzle is None:
        raise HTTPException(status_code=404, detail="Puzzle not found.")

    return _progress_response(puzzle, progress)


@router.get("/{puzzle_id}", response_model=PuzzleRead)
def get_puzzle(
    puzzle_id: str,
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Retrieve a puzzle only when it belongs to the requesting device."""
    play = db.scalar(
        select(PuzzlePlay).where(
            PuzzlePlay.puzzle_id == puzzle_id,
            PuzzlePlay.device_id == device.id,
        )
    )

    if play is None:
        raise HTTPException(status_code=404, detail="Puzzle not found.")

    puzzle = db.scalar(
        select(Puzzle)
        .options(selectinload(Puzzle.words))
        .where(
            Puzzle.id == puzzle_id,
            Puzzle.published.is_(True),
        )
    )

    if puzzle is None:
        raise HTTPException(status_code=404, detail="Puzzle not found.")

    return _public_puzzle(puzzle)


@router.post(
    "/{puzzle_id}/validate",
    response_model=SelectionResponse,
)
def validate_word_selection(
    puzzle_id: str,
    payload: SelectionRequest,
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Validate a selection and persist each correctly discovered word.

    A puzzle must belong to the requesting device. The progress row is
    locked during updates so concurrent selections cannot count the same
    answer twice. This endpoint never deducts another play or token.
    """
    play = db.scalar(
        select(PuzzlePlay).where(
            PuzzlePlay.puzzle_id == puzzle_id,
            PuzzlePlay.device_id == device.id,
        )
    )

    if play is None:
        raise HTTPException(status_code=404, detail="Puzzle not found.")

    progress = db.scalar(
        select(PuzzleProgress)
        .where(PuzzleProgress.puzzle_play_id == play.id)
        .with_for_update()
    )

    if progress is None:
        raise HTTPException(
            status_code=409,
            detail="Saved progress is not available for this puzzle.",
        )

    puzzle = db.scalar(
        select(Puzzle)
        .options(selectinload(Puzzle.words))
        .where(
            Puzzle.id == puzzle_id,
            Puzzle.published.is_(True),
        )
    )

    if puzzle is None:
        raise HTTPException(status_code=404, detail="Puzzle not found.")

    total_words = progress.total_words
    found_ids = {str(value) for value in (progress.found_word_ids or [])}

    if progress.completed_at is not None:
        return SelectionResponse(
            correct=False,
            word=None,
            status="completed",
            message="This puzzle has already been completed.",
            words_found=len(found_ids),
            total_words=total_words,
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

    selected_endpoints = {
        (payload.start_row, payload.start_col),
        (payload.end_row, payload.end_col),
    }

    matched_word = next(
        (
            item
            for item in puzzle.words
            if {
                (item.start_row, item.start_col),
                (item.end_row, item.end_col),
            } == selected_endpoints
        ),
        None,
    )

    if matched_word is None:
        return SelectionResponse(
            correct=False,
            word=None,
            status="incorrect",
            message="That selection is not a hidden word.",
            words_found=len(found_ids),
            total_words=total_words,
        )

    if str(matched_word.id) in found_ids:
        return SelectionResponse(
            correct=False,
            word=matched_word.answer_text,
            status="already_found",
            message="This word has already been found.",
            words_found=len(found_ids),
            total_words=total_words,
        )

    # Save the answer record ID, not just its text. This preserves the
    # exact location of the discovered word in the original grid.
    found_ids.add(str(matched_word.id))
    progress.found_word_ids = sorted(found_ids)
    progress.words_found = len(found_ids)
    progress.updated_at = datetime.now(timezone.utc)

    if progress.words_found >= progress.total_words:
        progress.completed_at = datetime.now(timezone.utc)
        response_status = "completed"
        response_message = "Excellent! You found every word. Puzzle completed!"
    else:
        response_status = "found"
        response_message = "Correct word! Your progress has been saved."

    db.commit()

    return SelectionResponse(
        correct=True,
        word=matched_word.answer_text,
        status=response_status,
        message=response_message,
        words_found=progress.words_found,
        total_words=progress.total_words,
    )
