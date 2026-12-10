from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.db.base import Base
from app.db.session import engine
from app import models  # noqa: F401 - register SQLAlchemy models
from app.routers import categories, puzzles


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Convenient for local development. Production should use Alembic migrations.
    if settings.auto_create_tables and settings.app_env == "development":
        Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="WordQuest puzzle generation and gameplay API",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(categories.router, prefix=settings.api_v1_prefix)
app.include_router(puzzles.router, prefix=settings.api_v1_prefix)


@app.get("/health", tags=["Health"])
def health():
    return {"status": "ok", "service": "wordquest-api", "version": "0.1.0"}
