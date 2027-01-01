"""Consolidated tests for the reusable Shared Wallet feature.

All tests use a private in-memory SQLite database. They never use the
application's configured DATABASE_URL and never connect to production.

SQLite is suitable for these functional tests, but it does not prove
PostgreSQL SELECT FOR UPDATE or real concurrent-request behaviour.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Import the package so every model is registered with Base.metadata.
import app.models  # noqa: F401

from app.core.config import settings
from app.db.base import Base
from app.models.player import (
    AccessCode,
    AccessCodeAttempt,
    AccessCodeEnrollment,
    DeviceAccessGrant,
    PlayerAccount,
    PlayerDevice,
    PuzzlePlay,
    PuzzleProgress,
    TokenTransaction,
    TokenWallet,
)
from app.models.puzzle import Puzzle, PuzzleWord
from app.schemas.access_code import (
    AccessCodeActivationRequest,
    AccessCodeCreateRequest,
)
from app.schemas.puzzle import GeneratePuzzleRequest
from app.services.access_codes import hash_access_code
from app.routers import access_codes, puzzles


@pytest.fixture()
def db(monkeypatch):
    """Create an isolated database for one test."""
    monkeypatch.setattr(
        settings,
        "access_code_pepper",
        "test-only-shared-wallet-pepper-0123456789abcdef",
        raising=False,
    )

    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    Base.metadata.create_all(bind=engine)

    TestSession = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    session = TestSession()

    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def make_player(db, uid: str, display_name: str) -> PlayerAccount:
    player = PlayerAccount(
        firebase_uid=uid,
        display_name=display_name,
        email=f"{uid}@example.test",
    )
    db.add(player)
    db.flush()
    return player


def make_device(
    db,
    player: PlayerAccount,
    *,
    free_plays_used: int = 0,
    token_suffix: str = "device",
) -> PlayerDevice:
    token_hash = sha256(
        f"{player.firebase_uid}-{token_suffix}".encode("utf-8")
    ).hexdigest()

    device = PlayerDevice(
        player_id=player.id,
        device_token_hash=token_hash,
        free_plays_used=free_plays_used,
    )
    db.add(device)
    db.flush()
    return device


def make_shared_code(
    db,
    owner: PlayerAccount,
    *,
    max_members: int | None = None,
    active: bool = True,
) -> AccessCode:
    code = AccessCode(
        owner_player_id=owner.id,
        code_hash=hash_access_code("123456"),
        mode="shared_wallet",
        label="Test Shared Wallet",
        max_members=max_members,
        allocated_credits=0,
        remaining_credits=0,
        used_credits=0,
        voucher_tokens=0,
        is_active=active,
    )
    db.add(code)
    db.flush()
    return code


def attach_shared_wallet(
    db,
    code: AccessCode,
    member: PlayerAccount,
    device: PlayerDevice,
) -> AccessCodeEnrollment:
    enrollment = AccessCodeEnrollment(
        access_code_id=code.id,
        player_id=member.id,
    )
    grant = DeviceAccessGrant(
        device_id=device.id,
        access_code_id=code.id,
        is_active=True,
    )
    db.add_all([enrollment, grant])
    db.flush()
    return enrollment


def install_fake_puzzle_generator(monkeypatch):
    """Replace puzzle generation while retaining real puzzle DB records."""

    def fake_create_puzzle(*args, **kwargs):
        # Support the router's keyword or positional invocation.
        db_session = kwargs.get("db")
        payload = kwargs.get("payload")
        generation_type = kwargs.get("generation_type", "dynamic")

        if db_session is None and args:
            db_session = args[0]
        if payload is None and len(args) > 2:
            payload = args[2]
        if len(args) > 3:
            generation_type = args[3]

        assert db_session is not None
        assert payload is not None

        answers = payload.words or ["CAT", "DOG"]

        puzzle = Puzzle(
            title=payload.title or "Shared Wallet test puzzle",
            description="Created by the isolated test fixture.",
            category_id=None,
            difficulty=payload.difficulty,
            grid_size=8,
            language=payload.language,
            generation_type=generation_type,
            grid_data=[["A" for _ in range(8)] for _ in range(8)],
            published=True,
        )
        db_session.add(puzzle)
        db_session.flush()

        for index, answer in enumerate(answers):
            db_session.add(
                PuzzleWord(
                    puzzle_id=puzzle.id,
                    word_id=None,
                    answer_text=answer.upper(),
                    start_row=index,
                    start_col=0,
                    end_row=index,
                    end_col=max(len(answer) - 1, 0),
                    direction="horizontal",
                )
            )

        db_session.flush()
        return puzzle

    monkeypatch.setattr(puzzles, "_create_puzzle", fake_create_puzzle)


def test_shared_wallet_schema_accepts_unlimited_and_limited_members():
    unlimited = AccessCodeCreateRequest(
        mode="shared_wallet",
        label="Family",
    )
    limited = AccessCodeCreateRequest(
        mode="shared_wallet",
        label="Friends",
        max_members=5,
    )

    assert unlimited.max_members is None
    assert limited.max_members == 5


def test_shared_wallet_schema_rejects_invalid_member_limits():
    with pytest.raises(ValidationError):
        AccessCodeCreateRequest(
            mode="shared_wallet",
            max_members=0,
        )

    with pytest.raises(ValidationError):
        AccessCodeCreateRequest(
            mode="prepaid",
            credits=10,
            max_members=5,
        )


def test_activation_enrols_registered_account_and_enforces_member_cap(
    db,
    monkeypatch,
):
    owner = make_player(db, "owner-uid", "Wallet Owner")
    first_member = make_player(db, "member-one-uid", "First Member")
    second_member = make_player(db, "member-two-uid", "Second Member")

    first_device = make_device(
        db,
        first_member,
        token_suffix="first-device",
    )
    second_device = make_device(
        db,
        second_member,
        token_suffix="second-device",
    )

    code = make_shared_code(db, owner, max_members=1)
    db.commit()

    # The test token is the Firebase UID. No Firebase network call is made.
    monkeypatch.setattr(
        access_codes,
        "verify_firebase_id_token",
        lambda token: {"uid": token},
    )

    request = AccessCodeActivationRequest(code="123456")

    result = access_codes.activate_access_code(
        request,
        authorization="Bearer member-one-uid",
        device=first_device,
        db=db,
    )

    assert result.active is True
    assert result.mode == "shared_wallet"

    enrollments = db.scalars(
        select(AccessCodeEnrollment).where(
            AccessCodeEnrollment.access_code_id == code.id
        )
    ).all()
    assert len(enrollments) == 1
    assert enrollments[0].player_id == first_member.id

    grant = db.scalar(
        select(DeviceAccessGrant).where(
            DeviceAccessGrant.device_id == first_device.id,
            DeviceAccessGrant.access_code_id == code.id,
        )
    )
    assert grant is not None
    assert grant.is_active is True

    # A different registered account must not exceed the one-member cap.
    with pytest.raises(HTTPException) as exc:
        access_codes.activate_access_code(
            request,
            authorization="Bearer member-two-uid",
            device=second_device,
            db=db,
        )

    assert exc.value.status_code == 409

    enrollments_after = db.scalars(
        select(AccessCodeEnrollment).where(
            AccessCodeEnrollment.access_code_id == code.id
        )
    ).all()
    assert len(enrollments_after) == 1


def test_shared_wallet_charges_owner_before_member_free_plays_and_is_idempotent(
    db,
    monkeypatch,
):
    owner = make_player(db, "billing-owner-uid", "Owner")
    member = make_player(db, "billing-member-uid", "Member")

    device = make_device(
        db,
        member,
        free_plays_used=0,
    )

    owner_wallet = TokenWallet(
        player_id=owner.id,
        balance=2,
        puzzle_credits_remaining=0,
    )
    member_wallet = TokenWallet(
        player_id=member.id,
        balance=9,
        puzzle_credits_remaining=0,
    )
    db.add_all([owner_wallet, member_wallet])

    code = make_shared_code(db, owner)
    enrollment = attach_shared_wallet(db, code, member, device)
    db.commit()

    monkeypatch.setattr(
        puzzles,
        "_get_optional_firebase_player",
        lambda db, authorization, device: member,
    )
    install_fake_puzzle_generator(monkeypatch)

    payload = GeneratePuzzleRequest(
        words=["CAT", "DOG"],
        difficulty="easy",
    )

    kwargs = {
        "db": db,
        "device_id": device.id,
        "payload": payload,
        "source": ["CAT", "DOG"],
        "generation_type": "dynamic",
        "idempotency_key": "shared-wallet-idempotency-001",
        "authorization": "Bearer test-member-token",
    }

    first_result = puzzles._metered_create(**kwargs)

    assert first_result.id

    db.refresh(owner_wallet)
    db.refresh(member_wallet)
    db.refresh(device)
    db.refresh(code)
    db.refresh(enrollment)

    # One whole token is exchanged for two puzzle credits.
    assert owner_wallet.balance == 1
    assert owner_wallet.puzzle_credits_remaining == (
        settings.puzzles_per_token - 1
    )

    # The member's own wallet and free-play allowance are untouched.
    assert member_wallet.balance == 9
    assert member_wallet.puzzle_credits_remaining == 0
    assert device.free_plays_used == 0

    play = db.scalar(
        select(PuzzlePlay).where(
            PuzzlePlay.idempotency_key
            == "shared-wallet-idempotency-001"
        )
    )
    assert play is not None
    assert play.access_type == "code_wallet"
    assert play.player_id == member.id
    assert play.access_code_id == code.id
    assert play.device_id == device.id

    assert code.used_credits == 1
    assert enrollment.last_used_at is not None

    transaction = db.scalar(
        select(TokenTransaction).where(
            TokenTransaction.player_id == owner.id,
            TokenTransaction.transaction_type == "puzzle_play",
        )
    )
    assert transaction is not None
    assert transaction.amount == -1

    # Retrying the same request returns the original puzzle and does not
    # consume another token, puzzle credit, or Shared Wallet usage count.
    second_result = puzzles._metered_create(**kwargs)

    assert second_result.id == first_result.id

    db.refresh(owner_wallet)
    db.refresh(member_wallet)
    db.refresh(device)
    db.refresh(code)

    assert owner_wallet.balance == 1
    assert owner_wallet.puzzle_credits_remaining == (
        settings.puzzles_per_token - 1
    )
    assert member_wallet.balance == 9
    assert device.free_plays_used == 0
    assert code.used_credits == 1

    play_count = db.scalar(
        select(func.count(PuzzlePlay.id)).where(
            PuzzlePlay.idempotency_key
            == "shared-wallet-idempotency-001"
        )
    )
    assert play_count == 1


def test_shared_wallet_rejects_puzzle_when_owner_has_no_credits(
    db,
    monkeypatch,
):
    owner = make_player(db, "empty-owner-uid", "Empty Owner")
    member = make_player(db, "funded-member-uid", "Funded Member")

    device = make_device(db, member)

    owner_wallet = TokenWallet(
        player_id=owner.id,
        balance=0,
        puzzle_credits_remaining=0,
    )
    member_wallet = TokenWallet(
        player_id=member.id,
        balance=5,
        puzzle_credits_remaining=0,
    )
    db.add_all([owner_wallet, member_wallet])

    code = make_shared_code(db, owner)
    attach_shared_wallet(db, code, member, device)
    db.commit()

    monkeypatch.setattr(
        puzzles,
        "_get_optional_firebase_player",
        lambda db, authorization, device: member,
    )
    install_fake_puzzle_generator(monkeypatch)

    payload = GeneratePuzzleRequest(
        words=["CAT", "DOG"],
        difficulty="easy",
    )

    with pytest.raises(HTTPException) as exc:
        puzzles._metered_create(
            db=db,
            device_id=device.id,
            payload=payload,
            source=["CAT", "DOG"],
            generation_type="dynamic",
            idempotency_key="shared-wallet-insufficient-001",
            authorization="Bearer test-member-token",
        )

    assert exc.value.status_code == 402

    db.refresh(owner_wallet)
    db.refresh(member_wallet)
    db.refresh(device)

    assert owner_wallet.balance == 0
    assert owner_wallet.puzzle_credits_remaining == 0

    # The member's own funds are not silently substituted.
    assert member_wallet.balance == 5
    assert device.free_plays_used == 0

    assert db.scalar(select(func.count(PuzzlePlay.id))) == 0
    assert db.scalar(select(func.count(PuzzleProgress.id))) == 0
