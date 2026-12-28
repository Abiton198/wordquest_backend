
"""Player token-wallet and purchase-quote API.

Routes:
    GET  /wallet
    POST /wallet/quote
    GET  /wallet/transactions

Wallet design:
    - One complete token provides settings.puzzles_per_token plays.
    - puzzle_credits_remaining stores already-paid-for plays remaining
      from a token that has been partially consumed.
    - The total available puzzle plays are calculated from both values.
    - Token purchases are not credited through this router.

A future payment integration must verify the payment provider's
server-side callback before adding tokens to a player's wallet.
A browser redirect or frontend payment-success message must never
be treated as proof of payment.
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.player import (
    PlayerAccount,
    TokenTransaction,
    TokenWallet,
)
from app.schemas.player import (
    TokenQuoteRead,
    TokenQuoteRequest,
    TokenTransactionRead,
    WalletRead,
)
from app.services.player_auth import get_current_player
from app.services.pricing import (
    calculate_token_quote,
    calculate_token_quote_for_budget,
)

router = APIRouter(
    prefix="/wallet",
    tags=["Token wallet and pricing"],
)


def _get_wallet(
    db: Session,
    player: PlayerAccount,
) -> TokenWallet:
    """Retrieve the wallet belonging to a registered player.

    If an older account does not yet have a wallet, initialize one
    with zero complete tokens and zero remaining puzzle credits.

    Args:
        db:
            Active SQLAlchemy database session.

        player:
            Authenticated player whose wallet is required.

    Returns:
        The existing or newly initialized TokenWallet.

    Note:
        Wallet creation is committed here because this helper is used
        by read-only wallet requests. A future wallet-writing service
        should manage wallet creation inside its own transaction.
    """
    wallet = db.scalar(
        select(TokenWallet).where(
            TokenWallet.player_id == player.id
        )
    )

    if wallet:
        return wallet

    wallet = TokenWallet(
        player_id=player.id,
        balance=0,
        puzzle_credits_remaining=0,
    )

    db.add(wallet)
    db.commit()
    db.refresh(wallet)

    return wallet


def _calculate_puzzle_equivalent(
    wallet: TokenWallet,
) -> int:
    """Calculate all puzzle plays available from the wallet.

    A whole token provides the configured number of puzzle plays.
    Any remaining puzzle credits are added to that amount.

    Args:
        wallet:
            Player's token wallet.

    Returns:
        Total available puzzle plays.

    Example:
        If the player has 3 tokens and 1 remaining puzzle credit,
        and each token provides 2 plays, the result is 7.
    """
    return (
        wallet.balance * settings.puzzles_per_token
        + wallet.puzzle_credits_remaining
    )


@router.get(
    "",
    response_model=WalletRead,
)
def get_wallet(
    player: PlayerAccount = Depends(get_current_player),
    db: Session = Depends(get_db),
):
    """Return the authenticated player's current wallet.

    The response includes:
        - Complete token balance.
        - Remaining puzzle credits.
        - Configured puzzles per token.
        - Combined available puzzle-play equivalent.
        - Wallet currency.

    The frontend should use puzzle_equivalent when displaying the
    total number of puzzle plays available from purchased tokens.
    """
    wallet = _get_wallet(db, player)

    return WalletRead(
        balance=wallet.balance,
        puzzle_credits_remaining=wallet.puzzle_credits_remaining,
        puzzles_per_token=settings.puzzles_per_token,
        puzzle_equivalent=_calculate_puzzle_equivalent(wallet),
        currency=settings.token_currency,
    )


@router.post(
    "/quote",
    response_model=TokenQuoteRead,
)
def create_purchase_quote(
    payload: TokenQuoteRequest,
):
    """Calculate a purchase quote without taking payment or crediting tokens.

    The backend performs the pricing calculation so that a modified
    frontend cannot choose its own discount or payable amount.

    Args:
        payload:
            Requested token quantity.

    Returns:
        Complete quote containing token quantity, puzzle quantity,
        base price, discount and final payable amount.

    Raises:
        HTTPException 422:
            If the configured pricing service rejects the quantity.
    """
    try:
        # Calculate the quote using the customer's selected method.
        # The pricing service remains responsible for all validation,
        # bonus calculations and final payable amounts.
        if payload.tokens is not None:
            quote = calculate_token_quote(payload.tokens)
        else:
            quote = calculate_token_quote_for_budget(
                payload.amount_cents
            )

    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    return TokenQuoteRead(
        tokens=quote.tokens,
        bonus_tokens=quote.bonus_tokens,
        total_tokens=quote.total_tokens,
        puzzles=quote.puzzles,
        currency=quote.currency,
        base_price_cents=quote.base_price_cents,
        bonus_percent=quote.discount_percent,
        discount_percent=quote.discount_percent,
        discount_cents=quote.discount_cents,
        total_price_cents=quote.total_price_cents,
        savings_cents=quote.savings_cents,
        price_per_token_cents=quote.price_per_token_cents,
        price_per_puzzle_cents=quote.price_per_puzzle_cents,
    )

@router.get(
    "/transactions",
    response_model=list[TokenTransactionRead],
)
def get_wallet_transactions(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    player: PlayerAccount = Depends(get_current_player),
    db: Session = Depends(get_db),
):
    """Return recent token-wallet ledger entries.

    Only transactions belonging to the authenticated player are
    returned.

    Pagination prevents the API from returning an unlimited transaction
    history in a single request.

    Args:
        limit:
            Maximum number of transactions to return.

        offset:
            Number of transactions to skip.

        player:
            Authenticated player.

        db:
            Active SQLAlchemy database session.

    Returns:
        Transactions ordered from newest to oldest.
    """
    transactions = db.scalars(
        select(TokenTransaction)
        .where(TokenTransaction.player_id == player.id)
        .order_by(desc(TokenTransaction.created_at))
        .limit(limit)
        .offset(offset)
    ).all()

    return transactions
