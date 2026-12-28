
"""Central configuration for the WordQuest API.

Commercial settings are environment variables so prices, discounts,
free-play allowances and token conversion rates can be changed without
modifying application code.

Production secrets and database credentials belong in the deployment
environment and must never be committed to source control.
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

    # Free puzzle starts granted to each newly registered device.
    free_puzzle_plays: int = 5

    # One purchased token grants this many puzzle starts.
    puzzles_per_token: int = 2

    # ---------------------------------------------------------
    # Token pricing configuration
    # ---------------------------------------------------------

    # Base price of one token in the smallest currency unit.
    # ZAR uses cents: 50 means R0.50 per token.
    token_base_price_cents: int = 50

    # Currency used for the configured base token price.
    token_currency: str = "ZAR"

    # Minimum permitted checkout amount in cents.
    # R20.00 minimum after any applicable bulk discount.
    min_purchase_cents: int = 2000

    # Bulk discounts are applied to the base purchase amount.
    # Change these tiers without modifying application code.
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

    firebase_project_id: str | None = None

    # ---------------------------------------------------------
    # Shareable access-code security
    # ---------------------------------------------------------

    # Strong private HMAC secret for six-digit access codes.
    # Keep this identical across all backend instances.
    # Do not change it casually: existing codes depend on it.
    access_code_pepper: str | None = None

    # ---------------------------------------------------------
    # PayFast payment configuration
    # ---------------------------------------------------------

    # PayFast merchant credentials are private and must be supplied
    # through environment variables or a secure production secret store.
    payfast_merchant_id: str | None = None
    payfast_merchant_key: str | None = None
    payfast_passphrase: str | None = None

    # Always begin with sandbox mode. Set to false only when the
    # production PayFast account and live credentials are ready.
    payfast_sandbox: bool = True

    # Customer-facing destinations after checkout.
    # These are navigation destinations, NOT proof of payment.
    payfast_return_url: str = (
        "https://wordquest2.netlify.app/payment/success"
    )
    payfast_cancel_url: str = (
        "https://wordquest2.netlify.app/payment/cancelled"
    )

    # PayFast sends its server notification to this backend endpoint.
    # We will implement this endpoint in the payment router.
    payfast_notify_url: str | None = None

    # ---------------------------------------------------------
    # Pydantic settings configuration
    # ---------------------------------------------------------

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
