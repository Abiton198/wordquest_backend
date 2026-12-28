"""PayFast checkout and verified payment processing for WordQuest.

Security rules:
    - Only registered Firebase-authenticated players can create or view
      their purchases.
    - Purchase prices and token bonuses are calculated by the backend.
    - A purchase is saved as pending before the customer leaves for PayFast.
    - Browser redirects never credit a wallet.
    - Only a valid PayFast ITN can mark a purchase as paid.
    - Each purchase can credit its wallet only once.
"""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl
import uuid

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.player import PlayerAccount, TokenTransaction, TokenWallet
from app.models.purchase import TokenPurchase
from app.schemas.purchase import (
    CheckoutResponse,
    PurchaseCreateRequest,
    PurchaseStatusRead,
)
from app.services.payfast import (
    PayFastConfigurationError,
    build_checkout_fields,
    get_checkout_url,
    validate_itn_with_payfast,
    verify_itn_signature,
)
from app.services.player_auth import get_current_player
from app.services.pricing import (
    calculate_token_quote,
    calculate_token_quote_for_budget,
)

router = APIRouter(
    prefix="/payments",
    tags=["Token payments"],
)


def _utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _get_or_create_locked_wallet(
    db: Session,
    player: PlayerAccount,
) -> TokenWallet:
    """Retrieve and lock the wallet that will receive the purchase.

    The row lock prevents simultaneous transactions from overwriting
    one another when a wallet already exists.

    A new wallet is created when the player has never used the wallet.
    """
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


def _amount_to_cents(value: str) -> int | None:
    """Convert a PayFast decimal amount into exact integer cents.

    Floating-point conversion is deliberately avoided. Values containing
    fractions of a cent are rejected instead of rounded.
    """
    try:
        amount = Decimal(value.strip())
    except (InvalidOperation, AttributeError):
        return None

    if not amount.is_finite() or amount <= 0:
        return None

    cents = amount * 100

    if cents != cents.to_integral_value():
        return None

    return int(cents)


def _itn_error(
    detail: str,
    response_status: int = status.HTTP_400_BAD_REQUEST,
) -> HTTPException:
    """Create a consistent error response for invalid ITN notifications."""
    return HTTPException(
        status_code=response_status,
        detail=detail,
    )


@router.post(
    "/purchases",
    response_model=CheckoutResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_purchase(
    payload: PurchaseCreateRequest,
    db: Session = Depends(get_db),
    player: PlayerAccount = Depends(get_current_player),
):
    """Calculate and save a purchase before sending the player to PayFast.

    The request accepts exactly one of:
        - tokens: the number of paid tokens requested.
        - amount_cents: the maximum spending budget.

    All prices, bonus tokens and puzzle quantities are calculated on
    the backend. The browser cannot choose the final checkout amount.
    """
    # Fail early if the merchant has not completed PayFast configuration.
    if not all(
        (
            settings.payfast_merchant_id,
            settings.payfast_merchant_key,
            settings.payfast_notify_url,
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Online payments are not configured yet.",
        )

    try:
        if payload.tokens is not None:
            quote = calculate_token_quote(payload.tokens)
        else:
            quote = calculate_token_quote_for_budget(
                payload.amount_cents
            )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    # Generate an unpredictable merchant reference for this order.
    merchant_payment_id = f"WQ-{uuid.uuid4().hex}"

    # Save a complete snapshot so later configuration changes cannot
    # alter the commercial terms of an existing purchase.
    quote_snapshot = {
        "paid_tokens": quote.tokens,
        "bonus_tokens": quote.bonus_tokens,
        "total_tokens": quote.total_tokens,
        "puzzles": quote.puzzles,
        "bonus_percent": quote.discount_percent,
        "amount_cents": quote.total_price_cents,
        "currency": quote.currency,
        "base_price_cents": quote.base_price_cents,
        "price_per_token_cents": quote.price_per_token_cents,
        "price_per_puzzle_cents": quote.price_per_puzzle_cents,
    }

    purchase = TokenPurchase(
        player_id=player.id,
        merchant_payment_id=merchant_payment_id,
        payment_provider="payfast",
        tokens=quote.tokens,
        bonus_tokens=quote.bonus_tokens,
        total_tokens=quote.total_tokens,
        amount_cents=quote.total_price_cents,
        currency=quote.currency,
        status="pending",
        quote_snapshot=quote_snapshot,
    )

    try:
        db.add(purchase)
        db.flush()

        # Checkout values come from the saved purchase, not directly
        # from the incoming browser request.
        fields = build_checkout_fields(
            merchant_payment_id=purchase.merchant_payment_id,
            tokens=purchase.tokens,
            amount_cents=purchase.amount_cents,
            currency=purchase.currency,
            email_address=player.email,
            bonus_tokens=purchase.bonus_tokens,
        )

        db.commit()

    except PayFastConfigurationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PayFast checkout is not fully configured.",
        ) from exc

    except (IntegrityError, ValueError) as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The purchase could not be created.",
        ) from exc

    except Exception:
        db.rollback()
        raise

    return CheckoutResponse(
        purchase_id=purchase.id,
        checkout_url=get_checkout_url(),
        fields=fields,
    )


@router.get(
    "/purchases/{purchase_id}",
    response_model=PurchaseStatusRead,
)
def get_purchase_status(
    purchase_id: str,
    db: Session = Depends(get_db),
    player: PlayerAccount = Depends(get_current_player),
):
    """Return a purchase status only to the player who owns that purchase.

    This endpoint is suitable for checking payment status after the
    customer returns from PayFast. It never credits the wallet.
    """
    purchase = db.scalar(
        select(TokenPurchase).where(
            TokenPurchase.id == purchase_id,
            TokenPurchase.player_id == player.id,
        )
    )

    if purchase is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Purchase not found.",
        )

    return PurchaseStatusRead(
        purchase_id=purchase.id,
        status=purchase.status,
        tokens=purchase.total_tokens,
        amount_cents=purchase.amount_cents,
        currency=purchase.currency,
        created_at=purchase.created_at,
        paid_at=purchase.paid_at,
    )


@router.post(
    "/payfast/itn",
    status_code=status.HTTP_200_OK,
)
async def receive_payfast_itn(
    request: Request,
    db: Session = Depends(get_db),
):
    """Receive and independently verify a PayFast payment notification.

    A wallet is credited only after all of these checks succeed:
        1. The notification body is valid URL-encoded data.
        2. Critical fields are not duplicated.
        3. The PayFast signature is valid.
        4. The merchant ID matches our configured merchant.
        5. PayFast independently confirms the notification is VALID.
        6. The purchase reference exists and the payment amount matches.
        7. The notification reports COMPLETE.

    The purchase row is locked while it is processed. The unique wallet
    transaction idempotency key provides an additional duplicate-credit
    safeguard.
    """
    if not settings.payfast_merchant_id:
        raise _itn_error(
            "Payment merchant configuration is unavailable.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    raw_body = await request.body()

    if not raw_body:
        raise _itn_error("Empty payment notification.")

    try:
        # Keep the original field order and blank values for signature
        # verification. Do not convert this to a normal dictionary first.
        pairs = parse_qsl(
            raw_body.decode("utf-8"),
            keep_blank_values=True,
            strict_parsing=True,
        )
    except (UnicodeDecodeError, ValueError):
        raise _itn_error("Invalid payment notification format.")

    if not pairs:
        raise _itn_error("Payment notification contains no fields.")

    # These fields must occur exactly once. Duplicate values could
    # otherwise cause ambiguity between signature and business checks.
    critical_fields = {
        "merchant_id",
        "m_payment_id",
        "pf_payment_id",
        "payment_status",
        "amount_gross",
        "signature",
    }

    field_counts: dict[str, int] = {}

    for key, _ in pairs:
        normalized_key = key.lower()
        if normalized_key in critical_fields:
            field_counts[normalized_key] = (
                field_counts.get(normalized_key, 0) + 1
            )

    if any(
        field_counts.get(key, 0) != 1
        for key in critical_fields
    ):
        raise _itn_error(
            "Payment notification is missing required fields "
            "or contains duplicate fields."
        )

    fields = dict(pairs)

    supplied_signature = fields.get("signature", "")

    # Verify the submitted signature before contacting PayFast.
    if not verify_itn_signature(pairs, supplied_signature):
        raise _itn_error("Payment notification signature is invalid.")

    if fields.get("merchant_id") != settings.payfast_merchant_id.strip():
        raise _itn_error("Payment notification merchant ID does not match.")

    # Ask PayFast to independently confirm the original notification.
    try:
        is_valid = await validate_itn_with_payfast(raw_body)
    except (httpx.HTTPError, OSError):
        # A temporary network failure should allow PayFast to retry.
        raise _itn_error(
            "Payment verification is temporarily unavailable.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    if not is_valid:
        raise _itn_error("PayFast did not validate this notification.")

    merchant_payment_id = fields.get("m_payment_id", "").strip()
    provider_payment_id = fields.get("pf_payment_id", "").strip()
    payment_status = fields.get("payment_status", "").strip().upper()
    amount_cents = _amount_to_cents(fields.get("amount_gross", ""))

    if not merchant_payment_id or not provider_payment_id:
        raise _itn_error("Payment notification has an invalid payment ID.")

    if amount_cents is None:
        raise _itn_error("Payment notification has an invalid amount.")

    # Lock the purchase row so concurrent/repeated ITNs cannot credit
    # the same purchase twice.
    purchase = db.scalar(
        select(TokenPurchase)
        .where(
            TokenPurchase.merchant_payment_id == merchant_payment_id
        )
        .with_for_update()
    )

    if purchase is None:
        raise _itn_error("WordQuest purchase reference was not found.")

    if purchase.payment_provider != "payfast":
        raise _itn_error("Purchase payment provider does not match.")

    if purchase.currency != "ZAR":
        raise _itn_error("Purchase currency is not supported.")

    if amount_cents != purchase.amount_cents:
        raise _itn_error("Payment amount does not match the purchase.")

    # A repeated notification for the already-paid transaction is safe.
    if purchase.status == "paid":
        if purchase.provider_payment_id == provider_payment_id:
            return {"status": "already_processed"}

        raise _itn_error(
            "This purchase has already been paid using another payment ID."
        )

    # Prevent a PayFast payment ID from being attached to another order.
    existing_payment = db.scalar(
        select(TokenPurchase.id).where(
            TokenPurchase.provider_payment_id == provider_payment_id
        )
    )

    if existing_payment is not None:
        if existing_payment == purchase.id:
            return {"status": "already_processed"}

        raise _itn_error("PayFast payment ID has already been used.")

    # Failed or cancelled orders are not automatically reopened by a
    # later notification. A new checkout should create a new purchase.
    if purchase.status in {"failed", "cancelled"}:
        return {"status": "purchase_not_payable"}

    if payment_status == "FAILED":
        purchase.status = "failed"
        purchase.provider_payment_id = provider_payment_id
        db.commit()
        return {"status": "payment_failed"}

    if payment_status == "CANCELLED":
        purchase.status = "cancelled"
        purchase.provider_payment_id = provider_payment_id
        db.commit()
        return {"status": "payment_cancelled"}

    # Pending or other non-complete notifications never credit tokens.
    if payment_status != "COMPLETE":
        db.commit()
        return {"status": "payment_not_complete"}

    try:
        wallet = _get_or_create_locked_wallet(
            db,
            db.get(PlayerAccount, purchase.player_id),
        )

        # The unique idempotency key is tied to this individual purchase.
        idempotency_key = f"payfast-purchase:{purchase.id}"

        existing_transaction = db.scalar(
            select(TokenTransaction).where(
                TokenTransaction.idempotency_key == idempotency_key
            )
        )

        if existing_transaction is None:
            # Credit both paid and promotional bonus tokens.
            wallet.balance += purchase.total_tokens

            db.add(
                TokenTransaction(
                    player_id=purchase.player_id,
                    wallet_id=wallet.id,
                    amount=purchase.total_tokens,
                    transaction_type="purchase",
                    description=(
                        f"PayFast purchase: {purchase.tokens} paid tokens "
                        f"+ {purchase.bonus_tokens} bonus tokens"
                    ),
                    idempotency_key=idempotency_key,
                    metadata_json={
                        "purchase_id": purchase.id,
                        "merchant_payment_id": purchase.merchant_payment_id,
                        "provider_payment_id": provider_payment_id,
                        "paid_tokens": purchase.tokens,
                        "bonus_tokens": purchase.bonus_tokens,
                        "total_tokens": purchase.total_tokens,
                        "amount_cents": purchase.amount_cents,
                        "currency": purchase.currency,
                    },
                )
            )
        else:
            # If a previous transaction exists, do not credit again.
            # The purchase can safely be reconciled to its paid state.
            if (
                existing_transaction.player_id != purchase.player_id
                or existing_transaction.amount != purchase.total_tokens
            ):
                raise _itn_error(
                    "Existing wallet transaction does not match this purchase."
                )

        purchase.provider_payment_id = provider_payment_id
        purchase.status = "paid"
        purchase.paid_at = _utc_now()

        # Wallet credit and purchase status are committed atomically.
        db.commit()

    except HTTPException:
        db.rollback()
        raise

    except IntegrityError:
        db.rollback()
        # A concurrent duplicate notification may have won the unique
        # idempotency-key race. PayFast can safely retry this notification.
        raise _itn_error(
            "Payment processing encountered a concurrent update. Please retry.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    except Exception:
        db.rollback()
        raise

    return {"status": "payment_processed"}
