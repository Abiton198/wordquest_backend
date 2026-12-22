"""Owner management and device activation for WordQuest access codes.

Owner endpoints require a registered Firebase-authenticated player.
Device endpoints require X-Device-Token and also work for guest devices.

Prepaid allocations are reserved from the owner's wallet at creation.
Unused prepaid credits are returned when the owner revokes a code.
"""

from datetime import datetime, timezone
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.player import (
    AccessCode,
    DeviceAccessGrant,
    PlayerAccount,
    PlayerDevice,
    TokenTransaction,
    TokenWallet,
)
from app.schemas.access_code import (
    AccessCodeActionRead,
    AccessCodeActivationRead,
    AccessCodeActivationRequest,
    AccessCodeCreateRequest,
    AccessCodeCreatedRead,
    AccessCodeRead,
)

from app.services.player_auth import get_current_player, get_device

from app.services.access_codes import (
    as_utc,
    code_is_usable,
    generate_access_code,
    get_access_code_by_value,
    get_attempt_record,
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


def _get_or_create_locked_wallet(
    db: Session,
    player: PlayerAccount,
) -> TokenWallet:
    """Retrieve and lock a wallet, creating an empty wallet if necessary."""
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
            wallet = _get_or_create_locked_wallet(db, player)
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
    """List the authenticated owner's codes without exposing plaintext."""
    return db.scalars(
        select(AccessCode)
        .where(AccessCode.owner_player_id == player.id)
        .order_by(AccessCode.created_at.desc())
    ).all()


@router.post(
    "/activate",
    response_model=AccessCodeActivationRead,
)
def activate_access_code(
    payload: AccessCodeActivationRequest,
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

        if not code_is_usable(code):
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

    if not code_is_usable(code):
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

        if not code.is_active:
            return AccessCodeActionRead(
                success=True,
                message="This access code is already inactive.",
            )

        refunded = 0

        if code.mode == "prepaid" and code.remaining_credits > 0:
            refunded = code.remaining_credits
            wallet = _get_or_create_locked_wallet(db, player)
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