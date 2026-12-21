
"""Central configuration for the WordQuest API.

All commercial settings are environment variables so that prices, discounts,
free-play allowances and token conversion rates can be changed without
modifying application code.

Production secrets and database credentials must be configured in the
deployment environment, not committed to source control.
"""

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    app_name: str = "WordQuest API"
    app_env: str = "development"
    api_v1_prefix: str = "/api/v1"

    database_url: str = "sqlite:///./wordquest.db"

    cors_origins: str = (
        "http://localhost:5173,"
        "http://localhost:3000,"
        "https://wordquest2.netlify.app"
    )

    auto_create_tables: bool = True

    # ---------------------------------------------------------
    # Player access and free-play configuration
    # ---------------------------------------------------------

    # Every newly registered device receives this many free plays.
    # The allowance is stored in the database, not browser storage.
    free_puzzle_plays: int = 5

    # The number of puzzles granted by one purchased token.
    puzzles_per_token: int = 2

    # ---------------------------------------------------------
    # Token pricing configuration
    # ---------------------------------------------------------

    # Initial illustrative price: R10.00 per token.
    # Change this through TOKEN_BASE_PRICE_CENTS in deployment settings.
    token_base_price_cents: int = 1000

    # Initial currency. All prices are stored in cents.
    token_currency: str = "ZAR"

    # JSON discount tiers, ordered by minimum token quantity.
    #
    # Example:
    # [
    #   {"minimum_tokens": 1, "discount_percent": 0},
    #   {"minimum_tokens": 10, "discount_percent": 5},
    #   {"minimum_tokens": 25, "discount_percent": 10}
    # ]
    #
    # The pricing service validates these values before calculating quotes.
    token_discount_tiers: str = (
        '[{"minimum_tokens":1,"discount_percent":0},'
        '{"minimum_tokens":10,"discount_percent":5},'
        '{"minimum_tokens":25,"discount_percent":10},'
        '{"minimum_tokens":50,"discount_percent":15},'
        '{"minimum_tokens":100,"discount_percent":20},'
        '{"minimum_tokens":500,"discount_percent":30}]'
    )

    # ---------------------------------------------------------
    # Authentication configuration
    # ---------------------------------------------------------

    # Firebase project ID used to verify Google/Firebase ID tokens.
    # Configure FIREBASE_PROJECT_ID in your deployment environment.
    firebase_project_id: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env.local",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value):
        """Convert common PostgreSQL URLs to the psycopg SQLAlchemy format."""
        if isinstance(value, str):
            if value.startswith("postgres://"):
                return value.replace(
                    "postgres://",
                    "postgresql+psycopg://",
                    1,
                )

            if value.startswith("postgresql://"):
                return value.replace(
                    "postgresql://",
                    "postgresql+psycopg://",
                    1,
                )

        return value

    @property
    def cors_origin_list(self) -> list[str]:
        """Return configured frontend origins as a clean list."""
        return [
            origin.strip().rstrip("/")
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]


settings = Settings()
