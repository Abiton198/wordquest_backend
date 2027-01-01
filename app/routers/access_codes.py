"""Owner management and device activation for WordQuest access codes.

Owner endpoints require a registered Firebase-authenticated player.
Device endpoints require X-Device-Token and also work for guest devices.

Prepaid allocations are reserved from the owner's wallet at creation.
Unused prepaid credits are returned when the owner revokes a code.
"""

from datetime import datetime, timezone
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.player import (
    AccessCode,
    AccessCodeEnrollment,
    DeviceAccessGrant,
    PlayerAccount,
    PlayerDevice,
    PuzzlePlay,
    TokenTransaction,
    TokenWallet,
)
from app.schemas.access_code import (
    AccessCodeActionRead,
    AccessCodeActivationRead,
    AccessCodeActivationRequest,
    AccessCodeCreateRequest,
    AccessCodeCreatedRead,
    AccessCodeMemberRead,
    AccessCodeRead,
    VoucherCreateRequest,
    VoucherCreatedRead,
    VoucherRead,
    VoucherRedeemRequest,
    VoucherRedeemRead,
)

from app.services.firebase_auth import verify_firebase_id_token
from app.services.player_auth import get_current_player, get_device

from app.services.access_codes import (
    as_utc,
    code_is_usable,
    generate_access_code,
    get_access_code_by_value,
    get_attempt_record,
    get_player_attempt_record,
    hash_access_code,
    is_attempt_locked,
    record_failed_attempt,
    reset_attempts,
    utc_now,
)

router = APIRouter(
    prefix="/access-codes",
    tags=["Shareable access codes"],
)


def _get_locked_wallet(
    db: Session,
    player: PlayerAccount,
) -> TokenWallet:
    """Retrieve and lock an existing wallet for a voucher transfer.

    Wallet creation is deliberately excluded from this transfer operation.
    Account linking normally creates wallets. If a legacy account has no
    wallet, the account must initialise it through the normal wallet flow
    before a voucher can be redeemed. This avoids racing to create a unique
    wallet row while transferring tokens.
    """
    wallet = db.scalar(
        select(TokenWallet)
        .where(TokenWallet.player_id == player.id)
        .with_for_update()
    )

    if wallet is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "A wallet for one of these accounts has not been "
                "initialised. Please refresh the wallet and try again."
            ),
        )

    return wallet


def _wallet_credits(wallet: TokenWallet) -> int:
    """Return the wallet's complete puzzle-credit equivalent."""
    return (
        wallet.balance * settings.puzzles_per_token
        + wallet.puzzle_credits_remaining
    )


def _set_wallet_credits(wallet: TokenWallet, credits: int) -> None:
    """Store a total credit quantity without losing fractional-token value."""
    if settings.puzzles_per_token < 1:
        raise HTTPException(
            status_code=500,
            detail="Puzzle token configuration is invalid.",
        )

    wallet.balance, wallet.puzzle_credits_remaining = divmod(
        credits,
        settings.puzzles_per_token,
    )


def _record_credit_adjustment(
    db: Session,
    *,
    player: PlayerAccount,
    wallet: TokenWallet,
    key: str,
    description: str,
    credits: int,
    action: str,
) -> None:
    """Record a credit-only adjustment without inventing whole tokens.

    TokenTransaction.amount represents whole tokens. A credit allocation
    may be a fraction of a token, so the ledger amount remains zero and
    the exact puzzle-credit quantity is recorded in metadata_json.
    """
    db.add(
        TokenTransaction(
            player_id=player.id,
            wallet_id=wallet.id,
            amount=0,
            transaction_type="access_code",
            description=description,
            idempotency_key=key,
            metadata_json={
                "action": action,
                "puzzle_credits": credits,
            },
        )
    )

def _new_unique_code(db: Session) -> tuple[str, str]:
    """Generate a code whose digest is not already present."""
    for _ in range(20):
        plaintext = generate_access_code()
        digest = hash_access_code(plaintext)

        exists = db.scalar(
            select(AccessCode.id).where(AccessCode.code_hash == digest)
        )
        if exists is None:
            return plaintext, digest

    raise HTTPException(
        status_code=503,
        detail="Could not generate a unique access code. Please retry.",
    )

def _owner_code(
    db: Session,
    player: PlayerAccount,
    code_id: str,
    *,
    lock: bool = False,
) -> AccessCode:
    """Find a code belonging to this owner; never disclose another owner's."""
    query = select(AccessCode).where(
        AccessCode.id == code_id,
        AccessCode.owner_player_id == player.id,
    )
    if lock:
        query = query.with_for_update()

    code = db.scalar(query)
    if code is None:
        raise HTTPException(status_code=404, detail="Access code not found.")

    return code


@router.post(
    "",
    response_model=AccessCodeCreatedRead,
    status_code=status.HTTP_201_CREATED,
)
def create_access_code(
    payload: AccessCodeCreateRequest,
    player: PlayerAccount = Depends(get_current_player),
    db: Session = Depends(get_db),
):
    """Create a prepaid or shared-wallet code for the authenticated owner."""
    try:
        plaintext, digest = _new_unique_code(db)

        allocated = payload.credits or 0
        wallet = None

        if payload.mode == "prepaid":
            wallet = _get_locked_wallet(db, player)
            available = _wallet_credits(wallet)

            if available < allocated:
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail=(
                        f"Insufficient wallet credits. You have "
                        f"{available} puzzle credits available."
                    ),
                )

            _set_wallet_credits(wallet, available - allocated)

        code = AccessCode(
            owner_player_id=player.id,
            code_hash=digest,
            mode=payload.mode,
            label=payload.label,
            max_members=payload.max_members,
            allocated_credits=allocated,
            remaining_credits=allocated,
            used_credits=0,
            is_active=True,
            expires_at=payload.expires_at,
        )
        db.add(code)
        db.flush()

        if wallet is not None:
            _record_credit_adjustment(
                db,
                player=player,
                wallet=wallet,
                key=f"access-code-allocation:{code.id}",
                description="Puzzle credits reserved for a prepaid access code",
                credits=allocated,
                action="prepaid_allocation",
            )

        db.commit()
        db.refresh(code)

        return AccessCodeCreatedRead(
            **AccessCodeRead.model_validate(code).model_dump(),
            code=plaintext,
        )

    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="The access code could not be saved. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise


@router.get("", response_model=list[AccessCodeRead])
def list_access_codes(
    player: PlayerAccount = Depends(get_current_player),
    db: Session = Depends(get_db),
):
    """List the owner's prepaid and Shared Wallet codes without secrets.

    Token vouchers have their own /vouchers endpoint and are intentionally
    excluded here.

    For Shared Wallet entries, member history is assembled from enrollment
    records and successful code_wallet PuzzlePlay rows. The query returns
    only display names and usage dates/counts, never account IDs or emails.
    """
    codes = db.scalars(
        select(AccessCode)
        .where(
            AccessCode.owner_player_id == player.id,
            AccessCode.mode.in_(("prepaid", "shared_wallet")),
        )
        .order_by(AccessCode.created_at.desc())
    ).all()

    results = []

    for code in codes:
        code_read = AccessCodeRead.model_validate(code)

        # Prepaid codes do not have reusable account memberships.
        if code.mode != "shared_wallet":
            results.append(code_read)
            continue

        # Count only successful puzzle starts funded by this exact code
        # and attributed to the enrolled member account.
        member_rows = db.execute(
            select(
                AccessCodeEnrollment,
                PlayerAccount.display_name,
                func.count(PuzzlePlay.id),
            )
            .outerjoin(
                PlayerAccount,
                PlayerAccount.id == AccessCodeEnrollment.player_id,
            )
            .outerjoin(
                PuzzlePlay,
                and_(
                    PuzzlePlay.access_code_id == AccessCodeEnrollment.access_code_id,
                    PuzzlePlay.player_id == AccessCodeEnrollment.player_id,
                    PuzzlePlay.access_type == "code_wallet",
                ),
            )
            .where(AccessCodeEnrollment.access_code_id == code.id)
            .group_by(
                AccessCodeEnrollment.id,
                PlayerAccount.display_name,
            )
            .order_by(AccessCodeEnrollment.enrolled_at.asc())
        ).all()

        members = [
            AccessCodeMemberRead(
                display_name=display_name or "WordQuest member",
                enrolled_at=enrollment.enrolled_at,
                last_used_at=enrollment.last_used_at,
                puzzle_count=puzzle_count,
            )
            for enrollment, display_name, puzzle_count in member_rows
        ]

        results.append(
            code_read.model_copy(
                update={
                    "member_count": len(members),
                    "members": members,
                }
            )
        )

    return results


@router.post(
    "/vouchers",
    response_model=VoucherCreatedRead,
    status_code=status.HTTP_201_CREATED,
)
def create_token_voucher(
    payload: VoucherCreateRequest,
    player: PlayerAccount = Depends(get_current_player),
    db: Session = Depends(get_db),
):
    """Create a single-use whole-token voucher without reserving wallet funds.

    The owner's wallet is deliberately not changed here. It is debited only
    when a different registered account successfully redeems the voucher.
    """
    try:
        plaintext, digest = _new_unique_code(db)

        voucher = AccessCode(
            owner_player_id=player.id,
            code_hash=digest,
            mode="token_voucher",
            label=payload.label,
            allocated_credits=0,
            remaining_credits=0,
            used_credits=0,
            voucher_tokens=payload.tokens,
            is_active=True,
            expires_at=payload.expires_at,
        )
        db.add(voucher)
        db.commit()
        db.refresh(voucher)

        return VoucherCreatedRead(
            id=voucher.id,
            mode="token_voucher",
            label=voucher.label,
            voucher_tokens=voucher.voucher_tokens,
            is_active=voucher.is_active,
            expires_at=voucher.expires_at,
            created_at=voucher.created_at,
            code=plaintext,
        )

    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="The voucher could not be saved. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise


@router.get(
    "/vouchers",
    response_model=list[VoucherRead],
)
def list_token_vouchers(
    player: PlayerAccount = Depends(get_current_player),
    db: Session = Depends(get_db),
):
    """List the authenticated owner's vouchers and redemption status.

    Only the redeemer's display name is returned. Account IDs and email
    addresses are intentionally excluded from this owner-facing response.
    """
    rows = db.execute(
        select(AccessCode, PlayerAccount.display_name)
        .outerjoin(
            PlayerAccount,
            AccessCode.redeemed_by_player_id == PlayerAccount.id,
        )
        .where(
            AccessCode.owner_player_id == player.id,
            AccessCode.mode == "token_voucher",
        )
        .order_by(AccessCode.created_at.desc())
    ).all()

    now = utc_now()
    results = []

    for voucher, redeemer_display_name in rows:
        if voucher.redeemed_at is not None:
            voucher_status = "redeemed"
        elif voucher.revoked_at is not None or not voucher.is_active:
            voucher_status = "revoked"
        elif (
            voucher.expires_at is not None
            and as_utc(voucher.expires_at) <= now
        ):
            voucher_status = "expired"
        else:
            voucher_status = "active"

        results.append(
            VoucherRead(
                id=voucher.id,
                label=voucher.label,
                voucher_tokens=voucher.voucher_tokens,
                is_active=voucher.is_active,
                expires_at=voucher.expires_at,
                revoked_at=voucher.revoked_at,
                created_at=voucher.created_at,
                redeemed_at=voucher.redeemed_at,
                redeemed_by_display_name=(
                    redeemer_display_name
                    if voucher.redeemed_at is not None
                    else None
                ),
                status=voucher_status,
            )
        )

    return results



@router.post(
    "/vouchers/redeem",
    response_model=VoucherRedeemRead,
)
def redeem_token_voucher(
    payload: VoucherRedeemRequest,
    player: PlayerAccount = Depends(get_current_player),
    db: Session = Depends(get_db),
):
    """Transfer whole tokens from a voucher owner to this signed-in player.

    The voucher row serializes competing redemption attempts for the same
    code. Wallet rows are locked in sorted player-ID order to reduce
    deadlocks when two transfers happen in opposite directions.

    Both ledger entries and the redeemed marker are committed together.
    Existing fractional puzzle credits are never changed.
    """
    try:
        # Lock the receiving account before creating or locking its
        # persistent attempt bucket.
        locked_player = db.scalar(
            select(PlayerAccount)
            .where(PlayerAccount.id == player.id)
            .with_for_update()
        )

        if locked_player is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="The signed-in WordQuest account is unavailable.",
            )

        attempts = get_player_attempt_record(db, locked_player.id)

        if is_attempt_locked(attempts):
            until = as_utc(attempts.locked_until)
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    "Too many incorrect voucher attempts. Try again after "
                    f"{until.isoformat()}."
                ),
            )

        voucher = get_access_code_by_value(db, payload.code, lock=True)

        if (
            voucher is None
            or voucher.mode != "token_voucher"
            or not code_is_usable(voucher)
            or voucher.redeemed_at is not None
        ):
            record_failed_attempt(attempts)
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The voucher code is invalid or unavailable.",
            )

        # A voucher cannot be redeemed by its own owner.
        if voucher.owner_player_id == locked_player.id:
            record_failed_attempt(attempts)
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You cannot redeem your own voucher.",
            )

        owner = db.scalar(
            select(PlayerAccount).where(
                PlayerAccount.id == voucher.owner_player_id
            )
        )

        if owner is None:
            record_failed_attempt(attempts)
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The voucher code is invalid or unavailable.",
            )

        # Lock both existing wallets in deterministic player-ID order.
        # Account linking normally creates wallets. If either wallet is
        # missing, the helper fails safely; the account must initialise its
        # wallet through the normal wallet flow before redemption is retried.
        wallets_by_player_id: dict[str, TokenWallet] = {}

        for player_id in sorted((locked_player.id, owner.id)):
            account = (
                locked_player
                if player_id == locked_player.id
                else owner
            )
            wallets_by_player_id[player_id] = (
                _get_locked_wallet(db, account)
            )

        owner_wallet = wallets_by_player_id[owner.id]
        recipient_wallet = wallets_by_player_id[locked_player.id]
        token_amount = voucher.voucher_tokens

        if owner_wallet.balance < token_amount:
            # Do not charge the recipient or consume the voucher when
            # the owner no longer has enough whole tokens.
            reset_attempts(attempts)
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "The voucher owner does not currently have enough "
                    "whole tokens to complete this transfer. Please "
                    "contact them."
                ),
            )

        # Transfer whole tokens only. Preserve both puzzle-credit
        # remainders exactly as they were before redemption.
        owner_wallet.balance -= token_amount
        recipient_wallet.balance += token_amount

        # The unique idempotency keys provide an additional safeguard
        # against duplicate ledger entries for this voucher.
        db.add_all([
            TokenTransaction(
                player_id=owner.id,
                wallet_id=owner_wallet.id,
                amount=-token_amount,
                transaction_type="token_voucher_transfer",
                description=(
                    f"Transferred {token_amount} tokens by voucher"
                ),
                idempotency_key=f"voucher:{voucher.id}:debit",
                metadata_json={
                    "voucher_id": voucher.id,
                    "recipient_player_id": locked_player.id,
                },
            ),
            TokenTransaction(
                player_id=locked_player.id,
                wallet_id=recipient_wallet.id,
                amount=token_amount,
                transaction_type="token_voucher_transfer",
                description=(
                    f"Received {token_amount} tokens by voucher"
                ),
                idempotency_key=f"voucher:{voucher.id}:credit",
                metadata_json={
                    "voucher_id": voucher.id,
                    "owner_player_id": owner.id,
                },
            ),
        ])

        voucher.redeemed_by_player_id = locked_player.id
        voucher.redeemed_at = utc_now()
        voucher.is_active = False

        reset_attempts(attempts)

        # Wallet changes, ledger entries and voucher state are atomic.
        db.commit()

        return VoucherRedeemRead(
            success=True,
            message=(
                f"{token_amount} tokens have been added to your wallet."
            ),
            tokens_transferred=token_amount,
            owner_display_name=owner.display_name,
        )

    except HTTPException:
        # Failed-code counters are committed before their HTTP error
        # is raised. Roll back only if a transaction remains open.
        if db.in_transaction():
            db.rollback()
        raise

    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The voucher transfer could not be saved. Please retry.",
        ) from exc

    except Exception:
        db.rollback()
        raise


@router.post(
    "/activate",
    response_model=AccessCodeActivationRead,
)
def activate_access_code(
    payload: AccessCodeActivationRequest,
    authorization: str | None = Header(default=None),
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Activate a code on this device, with persistent failed-attempt limits."""
    try:
        # Serializes activation and first-time rate-limit bucket creation.
        locked_device = db.scalar(
            select(PlayerDevice)
            .where(PlayerDevice.id == device.id)
            .with_for_update()
        )
        if locked_device is None:
            raise HTTPException(status_code=401, detail="Device is invalid.")

        attempts = get_attempt_record(db, locked_device.id)

        if is_attempt_locked(attempts):
            until = as_utc(attempts.locked_until)
            db.rollback()
            raise HTTPException(
                status_code=429,
                detail=f"Too many incorrect attempts. Try again after {until.isoformat()}.",
            )

        code = get_access_code_by_value(db, payload.code, lock=True)

        if code is None:
            record_failed_attempt(attempts)
            db.commit()
            raise HTTPException(
                status_code=400,
                detail="The access code is invalid or unavailable.",
            )

        if code.mode == "token_voucher" or not code_is_usable(code):
            record_failed_attempt(attempts)
            db.commit()
            raise HTTPException(
                status_code=400,
                detail="The access code is invalid or unavailable.",
            )

        if code.mode == "prepaid" and code.remaining_credits < 1:
            db.commit()
            raise HTTPException(
                status_code=402,
                detail="This prepaid access code has no credits remaining.",
            )

        # Shared Wallet access is restricted to a registered account whose
        # existing WordQuest device is already linked to that same account.
        # Prepaid codes intentionally retain their guest-device compatibility.
        if code.mode == "shared_wallet":
            if not locked_device.player_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "A Shared Wallet requires a registered WordQuest "
                        "account. Sign in and link this device first."
                    ),
                )

            if not authorization:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=(
                        "Please sign in again before activating a Shared Wallet."
                    ),
                )

            scheme, separator, firebase_token = authorization.partition(" ")
            if (
                not separator
                or scheme.lower() != "bearer"
                or not firebase_token.strip()
            ):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="A valid Firebase sign-in is required.",
                )

            claims = verify_firebase_id_token(firebase_token.strip())
            firebase_uid = claims.get("uid")

            if not firebase_uid:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="The Firebase sign-in token is invalid.",
                )

            signed_in_player = db.scalar(
                select(PlayerAccount).where(
                    PlayerAccount.firebase_uid == firebase_uid
                )
            )

            if (
                signed_in_player is None
                or str(signed_in_player.id) != str(locked_device.player_id)
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "The signed-in account does not match the account "
                        "linked to this device."
                    ),
                )

            # The access-code row is already locked above. That lock
            # serializes first-time enrollments and membership-cap checks
            # for this particular Shared Wallet code.
            enrollment = db.scalar(
                select(AccessCodeEnrollment)
                .where(
                    AccessCodeEnrollment.access_code_id == code.id,
                    AccessCodeEnrollment.player_id == signed_in_player.id,
                )
                .with_for_update()
            )

            if enrollment is None:
                if code.max_members is not None:
                    enrolled_count = len(
                        db.scalars(
                            select(AccessCodeEnrollment.id).where(
                                AccessCodeEnrollment.access_code_id == code.id
                            )
                        ).all()
                    )

                    if enrolled_count >= code.max_members:
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail=(
                                "This Shared Wallet has reached its "
                                "membership limit."
                            ),
                        )

                enrollment = AccessCodeEnrollment(
                    access_code_id=code.id,
                    player_id=signed_in_player.id,
                )
                db.add(enrollment)

        reset_attempts(attempts)

        # A device may use only one active code at a time.
        grants = db.scalars(
            select(DeviceAccessGrant)
            .where(
                DeviceAccessGrant.device_id == locked_device.id,
                DeviceAccessGrant.is_active.is_(True),
            )
            .with_for_update()
        ).all()

        for grant in grants:
            grant.is_active = False

        grant = db.scalar(
            select(DeviceAccessGrant)
            .where(
                DeviceAccessGrant.device_id == locked_device.id,
                DeviceAccessGrant.access_code_id == code.id,
            )
            .with_for_update()
        )

        if grant is None:
            grant = DeviceAccessGrant(
                device_id=locked_device.id,
                access_code_id=code.id,
                is_active=True,
                granted_at=utc_now(),
            )
            db.add(grant)
        else:
            grant.is_active = True
            grant.granted_at = utc_now()

        db.commit()

        return AccessCodeActivationRead(
            active=True,
            mode=code.mode,
            label=code.label,
            remaining_credits=(
                code.remaining_credits if code.mode == "prepaid" else None
            ),
            message="Access code activated on this device.",
        )

    except HTTPException:
        # The failed-attempt path commits before raising. Do not undo it.
        if db.in_transaction():
            db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Activation could not be saved. Please retry.",
        ) from exc
    except Exception:
        db.rollback()
        raise


@router.get(
    "/activation",
    response_model=AccessCodeActivationRead,
)
def get_device_activation(
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Return the current device's active code status."""
    row = db.execute(
        select(DeviceAccessGrant, AccessCode)
        .join(AccessCode, AccessCode.id == DeviceAccessGrant.access_code_id)
        .where(
            DeviceAccessGrant.device_id == device.id,
            DeviceAccessGrant.is_active.is_(True),
        )
    ).first()

    if row is None:
        return AccessCodeActivationRead(
            active=False,
            message="No access code is activated on this device.",
        )

    grant, code = row

    if code.mode == "token_voucher" or not code_is_usable(code):
        grant.is_active = False
        db.commit()
        return AccessCodeActivationRead(
            active=False,
            message="The activated access code is no longer available.",
        )

    if code.mode == "prepaid" and code.remaining_credits < 1:
        grant.is_active = False
        db.commit()
        return AccessCodeActivationRead(
            active=False,
            message="The prepaid access code has no credits remaining.",
        )

    return AccessCodeActivationRead(
        active=True,
        mode=code.mode,
        label=code.label,
        remaining_credits=(
            code.remaining_credits if code.mode == "prepaid" else None
        ),
        message="Access code is active on this device.",
    )


@router.delete(
    "/activation",
    response_model=AccessCodeActionRead,
)
def deactivate_device_access_code(
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Deactivate all active access-code grants for this device."""
    grants = db.scalars(
        select(DeviceAccessGrant)
        .where(
            DeviceAccessGrant.device_id == device.id,
            DeviceAccessGrant.is_active.is_(True),
        )
        .with_for_update()
    ).all()

    for grant in grants:
        grant.is_active = False

    db.commit()
    return AccessCodeActionRead(
        success=True,
        message="Access code deactivated. Your normal wallet can be used.",
    )


@router.post(
    "/{code_id}/revoke",
    response_model=AccessCodeActionRead,
)
def revoke_access_code(
    code_id: str,
    player: PlayerAccount = Depends(get_current_player),
    db: Session = Depends(get_db),
):
    """Revoke a code and refund unused prepaid credits to its owner."""
    try:
        code = _owner_code(db, player, code_id, lock=True)

        if code.mode == "token_voucher" and code.redeemed_at is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This voucher has already been redeemed and cannot be revoked.",
            )

        if not code.is_active:
            return AccessCodeActionRead(
                success=True,
                message="This access code is already inactive.",
            )

        refunded = 0

        if code.mode == "prepaid" and code.remaining_credits > 0:
            refunded = code.remaining_credits
            wallet = _get_locked_wallet(db, player)
            _set_wallet_credits(
                wallet,
                _wallet_credits(wallet) + refunded,
            )

            _record_credit_adjustment(
                db,
                player=player,
                wallet=wallet,
                key=f"access-code-refund:{code.id}",
                description="Unused prepaid access-code credits refunded",
                credits=refunded,
                action="prepaid_refund",
            )

            # Preserve the historical used count while closing the allocation.
            code.allocated_credits = code.used_credits
            code.remaining_credits = 0

        code.is_active = False
        code.revoked_at = utc_now()

        db.query(DeviceAccessGrant).filter(
            DeviceAccessGrant.access_code_id == code.id,
            DeviceAccessGrant.is_active.is_(True),
        ).update(
            {"is_active": False},
            synchronize_session=False,
        )

        db.commit()
        return AccessCodeActionRead(
            success=True,
            message="Access code revoked.",
            refunded_credits=refunded,
        )

    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


@router.post(
    "/{code_id}/refresh",
    response_model=AccessCodeCreatedRead,
)

def refresh_access_code(
    code_id: str,
    player: PlayerAccount = Depends(get_current_player),
    db: Session = Depends(get_db),
):
    """
    Rotate an access code while preserving its remaining prepaid allocation.

    The old code is deactivated. Remaining credits are transferred to the
    new code, not refunded and re-reserved, so the owner's wallet is unchanged.

    All changes are committed together to prevent partial transfers.
    """
    try:
        old = _owner_code(db, player, code_id, lock=True)

        if old.mode == "token_voucher":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Token vouchers cannot be refreshed. Revoke the unused "
                    "voucher and create a new one."
                ),
            )

        if not code_is_usable(old):
            raise HTTPException(
                status_code=400,
                detail="Only active, unexpired access codes can be refreshed.",
            )

        # Generate a new unique code. The plaintext is returned only once.
        plaintext, digest = _new_unique_code(db)

        # Transfer the unused prepaid allocation to the replacement code.
        new_code = AccessCode(
            owner_player_id=player.id,
            code_hash=digest,
            mode=old.mode,
            label=old.label,
            max_members=old.max_members,
            allocated_credits=(
                old.remaining_credits if old.mode == "prepaid" else 0
            ),
            remaining_credits=(
                old.remaining_credits if old.mode == "prepaid" else 0
            ),
            used_credits=0,
            is_active=True,
            expires_at=old.expires_at,
        )

        db.add(new_code)
        db.flush()

        # Remove the transferred credits from the old prepaid code.
        if old.mode == "prepaid":
            old.allocated_credits = old.used_credits
            old.remaining_credits = 0

        # Deactivate the old code.
        old.is_active = False
        old.revoked_at = utc_now()

        # Existing devices must activate the replacement code.
        db.query(DeviceAccessGrant).filter(
            DeviceAccessGrant.access_code_id == old.id,
            DeviceAccessGrant.is_active.is_(True),
        ).update(
            {"is_active": False},
            synchronize_session=False,
        )

        db.commit()
        db.refresh(new_code)

        # Return the replacement code's details and its one-time plaintext.
        return AccessCodeCreatedRead(
            **AccessCodeRead.model_validate(new_code).model_dump(),
            code=plaintext,
        )

    except HTTPException:
        db.rollback()
        raise

    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="The refreshed code could not be saved. Please retry.",
        ) from exc

    except Exception:
        db.rollback()
        raise