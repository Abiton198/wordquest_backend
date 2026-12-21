
"""Player registration, guest-device management and account linking.

Routes:
    POST /players/guest
    GET  /players/device
    POST /players/link
    GET  /players/me

Account design:
    - Guests can register and play without Firebase authentication.
    - Every registered device has a server-issued credential.
    - Only a SHA-256 hash of the device credential is stored.
    - Firebase verifies the registered player's identity.
    - Guest devices can be linked to registered accounts.
    - Linking never resets the device's free-play counter.
    - Each registered player receives a token wallet.
    - Wallet responses include both complete tokens and remaining
      puzzle credits.

Account linking requires:
    - A valid X-Device-Token header.
    - A verified Firebase Bearer token.
"""

import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.player import (
    PlayerAccount,
    PlayerDevice,
    TokenWallet,
)
from app.schemas.player import (
    DeviceStatusRead,
    GuestRegistrationRead,
    PlayerLinkRead,
    PlayerRead,
)
from app.services.player_auth import (
    get_authenticated_claims,
    get_device,
    get_current_player,
    hash_device_token,
)

router = APIRouter(
    prefix="/players",
    tags=["Players and accounts"],
)


def _remaining_free_plays(device: PlayerDevice) -> int:
    """Calculate the unused free-play allowance for a device.

    The configured free allowance is reduced by the number of free
    plays already recorded against the device.

    The result is never allowed to become negative.

    Args:
        device:
            Device whose free-play usage must be checked.

    Returns:
        Number of free puzzle plays still available.
    """
    return max(
        settings.free_puzzle_plays - device.free_plays_used,
        0,
    )


def _calculate_puzzle_equivalent(
    wallet: TokenWallet,
) -> int:
    """Calculate total available puzzle plays from a player's wallet.

    Complete tokens and partially consumed token credits are both
    included in the result.

    Formula:

        balance * puzzles_per_token + puzzle_credits_remaining

    Args:
        wallet:
            Token wallet belonging to the player.

    Returns:
        Total available puzzle plays from purchased tokens.
    """
    return (
        wallet.balance * settings.puzzles_per_token
        + wallet.puzzle_credits_remaining
    )


def _get_or_create_wallet(
    db: Session,
    player: PlayerAccount,
) -> TokenWallet:
    """Retrieve a player's wallet or create its initial zero-balance wallet.

    The existing wallet row is locked when found. This helps prevent
    concurrent account operations from modifying the same wallet
    without observing the latest committed state.

    A new wallet starts with:
        balance = 0
        puzzle_credits_remaining = 0

    Args:
        db:
            Active SQLAlchemy database session.

        player:
            Player whose wallet is required.

    Returns:
        Existing or newly created TokenWallet.

    Note:
        This function uses db.flush(), not db.commit(), because the
        caller manages the complete account-link transaction.
    """
    wallet = db.scalar(
        select(TokenWallet)
        .where(TokenWallet.player_id == player.id)
        .with_for_update()
    )

    if wallet:
        return wallet

    wallet = TokenWallet(
        player_id=player.id,
        balance=0,
        puzzle_credits_remaining=0,
    )

    db.add(wallet)
    db.flush()

    return wallet


@router.post(
    "/guest",
    response_model=GuestRegistrationRead,
    status_code=status.HTTP_201_CREATED,
)
def register_guest_device(
    x_device_token: str | None = Header(
        default=None,
        alias="X-Device-Token",
    ),
    db: Session = Depends(get_db),
):
    """Register a new guest device or recover its existing session.

    If no device token is supplied:
        1. Generate a cryptographically secure random credential.
        2. Hash the credential using SHA-256.
        3. Store only the hash in the database.
        4. Return the raw credential once to the frontend.

    If an existing device token is supplied:
        1. Hash the supplied credential.
        2. Find the matching registered device.
        3. Update its last activity timestamp.
        4. Return its current free-play status.

    Args:
        x_device_token:
            Optional existing device credential supplied in the
            X-Device-Token request header.

        db:
            Active SQLAlchemy database session.

    Returns:
        Device identifier, optional newly issued credential and
        current free-play allowance.

    Raises:
        HTTPException 401:
            If an existing supplied credential is invalid.
    """
    issued_token = None

    if x_device_token:
        token_hash = hash_device_token(x_device_token)

        device = db.scalar(
            select(PlayerDevice)
            .where(PlayerDevice.device_token_hash == token_hash)
            .with_for_update()
        )

        if not device:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="The supplied device credential is invalid",
            )

        device.last_seen_at = datetime.now(timezone.utc)

    else:
        # Generate 32 bytes of cryptographically secure randomness.
        issued_token = secrets.token_urlsafe(32)

        device = PlayerDevice(
            device_token_hash=hash_device_token(issued_token),
            free_plays_used=0,
        )

        db.add(device)

    db.commit()
    db.refresh(device)

    return GuestRegistrationRead(
        device_id=device.id,
        device_token=issued_token,
        free_plays_total=settings.free_puzzle_plays,
        free_plays_used=device.free_plays_used,
        free_plays_remaining=_remaining_free_plays(device),
    )


@router.get(
    "/device",
    response_model=DeviceStatusRead,
)
def get_device_status(
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Return the current free-play allowance and account-link status.

    The device activity timestamp is updated whenever its status
    is retrieved.

    Args:
        device:
            Device authenticated through X-Device-Token.

        db:
            Active SQLAlchemy database session.

    Returns:
        Device registration status and remaining free plays.
    """
    device.last_seen_at = datetime.now(timezone.utc)
    db.commit()

    return DeviceStatusRead(
        device_id=device.id,
        registered=True,
        linked_to_account=device.player_id is not None,
        free_plays_total=settings.free_puzzle_plays,
        free_plays_used=device.free_plays_used,
        free_plays_remaining=_remaining_free_plays(device),
    )


@router.post(
    "/link",
    response_model=PlayerLinkRead,
)
def link_guest_device(
    claims: dict = Depends(get_authenticated_claims),
    device: PlayerDevice = Depends(get_device),
    db: Session = Depends(get_db),
):
    """Create or retrieve a player account and link the guest device.

    The Firebase UID is obtained exclusively from the verified
    Firebase token claims. The frontend cannot choose another user's
    Firebase UID.

    Linking behaviour:
        - Creates a player account if the Firebase UID is new.
        - Retrieves the existing player account otherwise.
        - Updates available profile details from Firebase.
        - Links the device to the authenticated account.
        - Preserves the device's existing free-play usage.
        - Creates a zero-balance wallet if one does not exist.
        - Returns complete tokens and remaining puzzle credits.

    Args:
        claims:
            Trusted claims returned by Firebase token verification.

        device:
            Device authenticated using its server-issued credential.

        db:
            Active SQLAlchemy database session.

    Returns:
        Player profile, device information and wallet balance.

    Raises:
        HTTPException 404:
            If the device registration no longer exists.

        HTTPException 409:
            If the device is already linked to a different account,
            or a concurrent account-creation operation conflicts.
    """
    firebase_uid = claims["uid"]

    email = claims.get("email")
    display_name = claims.get("name")

    try:
        # Lock the device row so simultaneous linking requests cannot
        # change its account ownership without observing the latest state.
        locked_device = db.scalar(
            select(PlayerDevice)
            .where(PlayerDevice.id == device.id)
            .with_for_update()
        )

        if not locked_device:
            raise HTTPException(
                status_code=404,
                detail="Device registration not found",
            )

        # Firebase UID is the trusted unique identifier for the account.
        player = db.scalar(
            select(PlayerAccount)
            .where(PlayerAccount.firebase_uid == firebase_uid)
            .with_for_update()
        )

        # A device must not silently move between different accounts.
        if locked_device.player_id and (
            not player or locked_device.player_id != player.id
        ):
            raise HTTPException(
                status_code=409,
                detail="This device is already linked to another account",
            )

        if not player:
            # First sign-in: create the registered player account.
            player = PlayerAccount(
                firebase_uid=firebase_uid,
                email=email,
                display_name=display_name,
            )

            db.add(player)
            db.flush()

        else:
            # Update profile details only when Firebase provides them.
            if email:
                player.email = email

            if display_name:
                player.display_name = display_name

        # Link the existing guest device without resetting free plays.
        locked_device.player_id = player.id
        locked_device.last_seen_at = datetime.now(timezone.utc)

        # Ensure the registered player has a wallet.
        wallet = _get_or_create_wallet(db, player)

        # Commit the account, device link and wallet together.
        db.commit()

        # Refresh persisted values before constructing the response.
        db.refresh(player)
        db.refresh(locked_device)
        db.refresh(wallet)

        return PlayerLinkRead(
            player=PlayerRead.model_validate(player),
            device_id=locked_device.id,
            free_plays_remaining=_remaining_free_plays(locked_device),
            wallet_balance=wallet.balance,
            wallet_puzzle_credits_remaining=(
                wallet.puzzle_credits_remaining
            ),
            wallet_puzzle_equivalent=(
                _calculate_puzzle_equivalent(wallet)
            ),
        )

    except IntegrityError as exc:
        db.rollback()

        # A simultaneous first-time sign-in may have created the same
        # Firebase UID or wallet in another request. Do not overwrite
        # or silently merge conflicting records.
        raise HTTPException(
            status_code=409,
            detail=(
                "The account was created by another request. "
                "Please retry account linking."
            ),
        ) from exc

    except HTTPException:
        db.rollback()
        raise


@router.get(
    "/me",
    response_model=PlayerRead,
)
def get_my_player_account(
    player: PlayerAccount = Depends(get_current_player),
):
    """Return the authenticated player's public account profile.

    Firebase verification and account lookup are handled by the
    get_current_player dependency.

    Args:
        player:
            Authenticated PlayerAccount.

    Returns:
        Public player profile matching PlayerRead.
    """
    return player
