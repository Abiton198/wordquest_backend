
"""Firebase authentication verification for WordQuest.

The frontend signs users in through Firebase Authentication and sends the
resulting Firebase ID token to this API.

The backend verifies the token cryptographically using Firebase Admin.
Only verified token claims are used to identify a player.

Credentials:
    In Google Cloud Run, use an attached service account with permission
    to verify Firebase Authentication tokens.

    Locally, use Application Default Credentials or configure a Firebase
    service account through GOOGLE_APPLICATION_CREDENTIALS.

    FIREBASE_PROJECT_ID must match the Firebase project.
"""

from functools import lru_cache

import firebase_admin
from firebase_admin import auth, credentials
from fastapi import HTTPException, status

from app.core.config import settings


@lru_cache(maxsize=1)
def get_firebase_app():
    """Initialize or retrieve the Firebase Admin application.

    Initialization is lazy: importing this module does not require Firebase
    credentials. Credentials are only needed when a protected endpoint is
    called.

    Returns:
        The initialized Firebase Admin application.

    Raises:
        RuntimeError: If the Firebase project ID is not configured or
            initialization fails.
    """
    if not settings.firebase_project_id:
        raise RuntimeError(
            "FIREBASE_PROJECT_ID has not been configured"
        )

    try:
        # Reuse the default app if another module already initialized it.
        try:
            app = firebase_admin.get_app()
        except ValueError:
            # Cloud Run can use its attached service account. Local
            # development can use GOOGLE_APPLICATION_CREDENTIALS.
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
            "Firebase Admin could not be initialized. "
            "Check the project ID and service-account credentials."
        ) from exc


def verify_firebase_id_token(id_token: str) -> dict:
    """Verify a Firebase ID token and return its trusted claims.

    Args:
        id_token: The bearer token supplied by the frontend.

    Returns:
        Verified Firebase token claims, including uid and optional profile
        information.

    Raises:
        HTTPException: If the token is invalid, expired or revoked.
    """
    try:
        app = get_firebase_app()

        claims = auth.verify_id_token(
            id_token,
            app=app,
            check_revoked=True,
        )

        if not claims.get("uid"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication token has no user identity",
            )

        return claims

    except HTTPException:
        raise

    except Exception as exc:
        # Do not expose Firebase internals or credential details to clients.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
        ) from exc
