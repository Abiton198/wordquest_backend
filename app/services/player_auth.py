
"""Authentication dependencies for WordQuest player endpoints.

There are two distinct forms of identity:

1. Device identity:
   Used to identify a guest browser/device and track its free plays.

2. Registered player identity:
   Established through a verified Firebase ID token.

The device credential is random and high entropy. Only its SHA-256 hash
is stored in the database.
"""

import hashlib

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.player import PlayerAccount, PlayerDevice
from app.services.firebase_auth import verify_firebase_id_token


def hash_device_token(token: str) -> str:
    """Return the SHA-256 hash of a device credential.

    Args:
        token: The original random device credential.

    Returns:
        A 64-character hexadecimal SHA-256 digest.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_device(
    x_device_token: str | None = Header(
        default=None,
        alias="X-Device-Token",
    ),
    db: Session = Depends(get_db),
) -> PlayerDevice:
    """Resolve a registered guest/player device from its request header.

    The browser must send X-Device-Token with each request that needs device
    identity.

    Raises:
        HTTPException 401: Missing or invalid device credential.
    """
    if not x_device_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Device registration is required",
        )

    token_hash = hash_device_token(x_device_token)

    device = db.scalar(
        select(PlayerDevice).where(
            PlayerDevice.device_token_hash == token_hash
        )
    )

    if not device:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Device credential is invalid. Register this device again.",
        )

    return device


def get_authenticated_claims(
    authorization: str | None = Header(default=None),
) -> dict:
    """Verify the Firebase bearer token supplied by a registered player.

    Expected header:
        Authorization: Bearer FIREBASE_ID_TOKEN

    The Firebase UID is accepted only after Firebase Admin verifies the
    token's signature, expiration and revocation status.
    """
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign-in is required",
        )

    scheme, separator, token = authorization.partition(" ")

    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A valid Bearer authentication token is required",
        )

    return verify_firebase_id_token(token.strip())


def get_current_player(
    claims: dict = Depends(get_authenticated_claims),
    db: Session = Depends(get_db),
) -> PlayerAccount:
    """Retrieve the WordQuest account associated with a verified Firebase UID.

    Firebase authentication and WordQuest account creation are separate:
    a verified Firebase user must first be linked through the registration
    endpoint before accessing account-only wallet functionality.
    """
    player = db.scalar(
        select(PlayerAccount).where(
            PlayerAccount.firebase_uid == claims["uid"]
        )
    )

    if not player:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="WordQuest account not found. Link your account first.",
        )

    return player
