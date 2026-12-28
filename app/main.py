
"""WordQuest FastAPI application entry point.

The application registers the vocabulary, puzzle, player and wallet routers.

Database schema changes are managed through Alembic in production.
Automatic table creation is retained only for local development.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.db.base import Base
from app.db.session import engine
from app import models  # noqa: F401 - register all SQLAlchemy models

from app.routers import categories, puzzles, players, wallet, access_codes, payments


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Run application startup and shutdown tasks.

    Local development can automatically create missing tables.
    Production database changes must be applied through Alembic migrations.
    """
    if (
        settings.auto_create_tables
        and settings.app_env == "development"
    ):
        Base.metadata.create_all(bind=engine)

    yield


app = FastAPI(
    title=settings.app_name,
    version="0.2.0",
    description=(
        "WordQuest vocabulary, puzzle gameplay, player accounts "
        "and token-wallet API"
    ),
    lifespan=lifespan,
)


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Existing application functionality.
app.include_router(
    categories.router,
    prefix=settings.api_v1_prefix,
)

app.include_router(
    puzzles.router,
    prefix=settings.api_v1_prefix,
)

# New player and wallet functionality.
app.include_router(
    players.router,
    prefix=settings.api_v1_prefix,
)

app.include_router(
    wallet.router,
    prefix=settings.api_v1_prefix,
)

# PayFast checkout, purchase status and verified payment notifications.
app.include_router(
    payments.router,
    prefix=settings.api_v1_prefix,
)

app.include_router(
    access_codes.router,
    prefix=settings.api_v1_prefix,
)


@app.get("/health", tags=["Health"])
def health():
    """Simple health check for deployment monitoring."""
    return {
        "status": "ok",
        "service": "wordquest-api",
        "version": "0.2.0",
    }
