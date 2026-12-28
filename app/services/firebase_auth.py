"""Firebase authentication verification for WordQuest.

The frontend sends Firebase ID tokens to the backend.
The Firebase Admin SDK verifies the token before WordQuest
uses its UID to identify a registered player.

Security:
    - Never log Firebase ID tokens.
    - Never log Authorization headers.
    - Log only exception types and error codes for diagnostics.
"""

import logging
from functools import lru_cache

import firebase_admin
from firebase_admin import auth, credentials
from fastapi import HTTPException, status

from app.core.config import settings


# Use structured, limited diagnostics without exposing credentials.
logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_firebase_app():
    """Initialize or retrieve the Firebase Admin application.

    Cloud Run uses its attached service account through
    Application Default Credentials.
    """
    if not settings.firebase_project_id:
        raise RuntimeError(
            "FIREBASE_PROJECT_ID has not been configured"
        )

    try:
        # Reuse the default app if it has already been initialized.
        try:
            app = firebase_admin.get_app()
        except ValueError:
            credential = credentials.ApplicationDefault()

            app = firebase_admin.initialize_app(
                credential,
                {
                    "projectId": settings.firebase_project_id,
                },
            )

        return app

    except Exception as exc:
        raise RuntimeError(
            "Firebase Admin initialization failed"
        ) from exc


def verify_firebase_id_token(id_token: str) -> dict:
    """Verify a Firebase ID token and return trusted claims.

    The verification and revocation-check stages are separated
    so Cloud Run logs can identify which stage is failing.
    The token itself is never written to logs.
    """

    # Stage 1: Initialize Firebase Admin.
    try:
        app = get_firebase_app()

    except Exception as exc:
        cause = exc.__cause__

        logger.error(
            "Firebase Admin initialization failed: "
            "exception_type=%s cause_type=%s",
            type(exc).__name__,
            type(cause).__name__ if cause else "none",
        )

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Firebase authentication service is unavailable",
        ) from exc

    try:
        claims = auth.verify_id_token(
            id_token,
            app=app,
            check_revoked=False,
        )
    except Exception as exc:
        logger.error(
            "Firebase ID token signature verification failed: "
            "exception_type=%s error_code=%s cause_type=%s",
            type(exc).__name__,
            getattr(exc, "code", "not_available"),
            type(exc.__cause__).__name__ if exc.__cause__ else "none",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
        ) from exc

    # Stage 2b: Check revocation / disabled status (diagnostic isolation).
    try:
        auth.verify_id_token(
            id_token,
            app=app,
            check_revoked=True,
        )
    except Exception as exc:
        logger.warning(
            "Firebase revocation check failed after valid JWT: "
            "exception_type=%s error_code=%s http_status=%s",
            type(exc).__name__,
            getattr(exc, "code", "not_available"),
            getattr(getattr(exc, "http_response", None), "status_code", "not_available"),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
        ) from exc

    # Stage 2: Verify token signature, audience, expiry and revocation.
    # try:
    #     claims = auth.verify_id_token(
    #         id_token,
    #         app=app,
    #         check_revoked=True,
    #     )
    #
    # except Exception as exc:
    #     logger.error(
    #         "Firebase ID token verification failed: "
    #         "exception_type=%s error_code=%s",
    #         type(exc).__name__,
    #         getattr(exc, "code", "not_available"),
    #     )
    #
    #     raise HTTPException(
    #         status_code=status.HTTP_401_UNAUTHORIZED,
    #         detail="Invalid or expired authentication token",
    #     ) from exc

        # Stage 2a: Verify token signature, audience, expiry (no user lookup).

    # Stage 3: Confirm the verified token contains a Firebase UID.
    if not claims.get("uid"):
        logger.error(
            "Firebase ID token verification succeeded "
            "but the UID claim was missing"
        )

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has no user identity",
        )

    return claims
