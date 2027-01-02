# WordQuest Backend API

The backend API for **WordQuest**, a responsive word-search game supporting guest play, registered accounts, persistent puzzle progress, token-based purchases, prepaid access codes, and Shared Wallet access.

Built with FastAPI, SQLAlchemy 2, PostgreSQL, Firebase Authentication, and PayFast.

---

## 1. Project Overview

The WordQuest backend manages the application's core business logic and data, including:

- Puzzle generation and server-side word-selection validation.
- Categories, subcategories, words, puzzles, and puzzle words.
- Guest device registration and account linking.
- Free puzzle allowances and usage tracking.
- Persistent unfinished puzzle progress and resume support.
- Token wallets and puzzle-credit calculations.
- Prepaid access codes and Shared Wallet access.
- Payment processing through PayFast.
- Idempotent puzzle creation and billing protection.
- Secure access to player-specific information.

The API is versioned under `/api/v1`.

## 2. Technology Stack

| Component | Technology |
|---|---|
| API framework | FastAPI |
| Language | Python 3.11+ |
| ORM | SQLAlchemy 2 |
| Database | PostgreSQL |
| Database migrations | Alembic |
| Authentication | Firebase Authentication |
| Payment provider | PayFast |
| Validation | Pydantic |
| Testing | Pytest |
| Production hosting | Google Cloud Run |
| Database hosting | Neon PostgreSQL |
| Secrets | Google Cloud Secret Manager |

SQLite may be used for isolated local development or testing where supported by the project configuration.

## 3. Main Features

### 3.1 Puzzle generation

The API supports:

- Dynamic puzzle generation from an explicit word list.
- Dynamic generation from approved category words.
- Prepared puzzle creation.
- Easy, Medium, and Hard difficulty levels.
- Reproducible layouts using an optional random seed.
- Horizontal, vertical, and diagonal word placement.
- Forward and reverse word placement.

Difficulty grid sizes:

| Difficulty | Grid | Maximum words |
|---|---:|---:|
| Easy | 8 × 8 | 8 |
| Medium | 12 × 12 | 15 |
| Hard | 16 × 16 | 25 |

The public puzzle response returns the visible grid and word list without exposing answer coordinates.

### 3.2 Server-side selection validation

The backend validates word selections against the stored puzzle solution.

- Coordinates are zero-based.
- Selection can be made from either endpoint.
- Valid selections are checked against stored answers.
- Found-word progress is persisted.
- Repeated selections are handled through the puzzle-progress logic.

The frontend is not trusted to determine whether a word selection is correct.

### 3.3 Guest devices and free plays

WordQuest supports guest devices before users create or sign in to an account.

The backend provides:

- Guest device registration.
- Device-token issuance.
- Device identification.
- Guest-to-account linking.
- Free-play tracking.
- Preservation of the guest's free-play history when linking an account.

The initial free allowance is **five puzzle plays per registered device**.

The device token is used to identify the guest device and is sent by the frontend with subsequent API requests.

The raw device token should be treated as a secret. The backend stores a cryptographic hash rather than the raw token.

### 3.4 Firebase authentication and account linking

Firebase Authentication provides user authentication.

Supported frontend authentication providers:

- Google.
- Phone authentication.

The backend verifies Firebase bearer tokens and associates authenticated requests with the corresponding player account.

Account linking connects an existing guest device to a registered player without silently creating a new guest identity or resetting the device's free-play history.

### 3.5 Token wallets and puzzle credits

WordQuest uses a token-based puzzle-credit system.

- One token provides two puzzle plays.
- Wallet balances are managed by the backend.
- Purchased tokens and bonus tokens are reflected in the wallet.
- The backend calculates available puzzle equivalents.
- Puzzle generation is metered server-side.

Current token pricing:

| Purchase | Paid tokens | Bonus tokens | Total tokens |
|---:|---:|---:|---:|
| R20 minimum | 40 | 0 | 40 |
| R25 | 50 | 2 | 52 |
| R50 | 100 | 10 | 110 |
| R100 | 200 | 36 | 236 |
| R250 | 500 | 125 | 625 |

One token equals two puzzle plays. The bonus structure is applied by the backend when the relevant purchase tier is reached.

The backend is the authority for wallet balances and billing. Frontend values must never be treated as proof of payment or available credits.

### 3.6 Prepaid access codes

Access codes allow puzzle usage to be funded through prepaid arrangements.

Supported access-code modes include:

- `prepaid`: prepaid puzzle credits.
- `shared_wallet`: access to an owner's wallet.

Access-code functionality includes code creation, activation, refresh, revocation, and usage tracking.

Access-code activation requires the appropriate registered-device and authenticated-player context.

### 3.7 Shared Wallet

Shared Wallet allows an owner to share their puzzle credits with other registered players.

The owner can:

- Create a Shared Wallet access code.
- Set an optional member limit.
- Set an optional expiry date.
- Share the activation code.
- View enrolled members.
- View member puzzle usage.
- Refresh or reissue the code.
- Revoke access.

Important rules:

- A Shared Wallet uses the owner's wallet balance.
- Members do not need to spend their own tokens while using an active Shared Wallet.
- Shared Wallet access takes priority over the member's free-play allowance.
- A member is counted once, even when using multiple devices under the same account.
- Optional membership limits apply to unique registered accounts.
- Refreshing a code invalidates the old code.
- Revoking the code invalidates the associated access.
- Membership and usage are tracked by the backend.

Shared Wallet is a general-purpose sharing feature and is not limited to schools or organisations.

### 3.8 Persistent puzzle progress

WordQuest supports saving and restoring unfinished puzzles.

The backend stores puzzle progress, including:

- The associated player.
- The active puzzle.
- Words already found.
- Progress information.
- Completion state and timestamps.

The frontend can retrieve the active unfinished puzzle and restore the player's previous progress.

Resuming an unfinished puzzle must not charge another free play, token, or access-code credit.

The validation process updates persistent progress as words are found. Completed puzzles are no longer treated as active unfinished puzzles.

### 3.9 PayFast payments

PayFast handles token purchases.

The backend is responsible for:

- Creating and tracking payment records.
- Processing PayFast payment notifications (ITN).
- Verifying payment notifications.
- Crediting the appropriate wallet after successful payment.
- Preventing duplicate payment processing.

A successful browser redirect alone must not be treated as proof of payment. Wallet crediting must be based on verified payment processing.

## 4. Project Structure

The backend is organised into application modules, database models, schemas, routers, and supporting scripts.

```text
wordquest_backend/
│
├── app/
│   ├── main.py
│   ├── database.py
│   │
│   ├── models/
│   │   ├── player.py
│   │   ├── puzzle.py
│   │   └── ...
│   │
│   ├── schemas/
│   │   └── ...
│   │
│   ├── routers/
│   │   ├── categories.py
│   │   ├── puzzles.py
│   │   ├── players.py
│   │   ├── access_codes.py
│   │   ├── payments.py
│   │   └── ...
│   │
│   └── ...
│
├── alembic/
│   └── versions/
│
├── scripts/
│   └── seed_demo.py
│
├── tests/
│
├── requirements.txt
├── alembic.ini
├── .env.example
└── README.md
```

The exact contents may change as the application develops.

## 5. Requirements

- Python 3.11 or newer.
- pip.
- Git.
- PostgreSQL for a PostgreSQL-backed local environment.
- Firebase project credentials for authentication testing.
- PayFast credentials for payment integration testing.

## 6. Local Installation

Clone the backend repository:

```bash
git clone https://github.com/Abiton198/wordquest_backend.git
cd wordquest_backend
```

Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

On Windows:

```powershell
.venv\Scripts\activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Create the environment file:

```bash
cp .env.example .env
```

Configure the environment variables using `.env.example` and the actual settings expected by the application.

### Database configuration

For a local PostgreSQL database, configure the database URL in `.env`:

```env
DATABASE_URL=postgresql+psycopg://wordquest:YOUR_PASSWORD@localhost:5432/wordquest
```

Create the database before starting the API.

**Important:** Always verify the database URL before running database migrations. Never run local migration commands against the production database unintentionally.

## 7. Database Migrations

WordQuest uses Alembic to manage database schema changes.

Migration files are stored in:

```text
alembic/versions/
```

For an isolated local development database, the migration command is:

```bash
alembic upgrade head
```

To inspect the current migration revision:

```bash
alembic current
```

To view migration history:

```bash
alembic history
```

New database schema changes must be accompanied by appropriate Alembic migrations.

**Production database warning:** The local development environment must never accidentally point at the production Neon database when running migration commands. Production migrations are managed through the configured Cloud Run deployment/startup process.

Do not use automatic table creation as a substitute for production migrations. Production uses:

```env
AUTO_CREATE_TABLES=false
```

## 8. Running the API

Start the development server:

```bash
uvicorn app.main:app --reload
```

Available local URLs:

| Service | URL |
|---|---|
| API | http://127.0.0.1:8000 |
| Swagger documentation | http://127.0.0.1:8000/docs |
| ReDoc | http://127.0.0.1:8000/redoc |
| Health check | http://127.0.0.1:8000/health |

The health endpoint can be used to check whether the API is responding.

## 9. API Endpoints

The API uses the `/api/v1` prefix.

The following are important implemented routes:

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | API health check |
| GET | `/api/v1/categories` | Retrieve categories |
| POST | `/api/v1/puzzles/generate` | Generate a puzzle |
| POST | `/api/v1/puzzles/{puzzle_id}/validate` | Validate a word selection |
| GET | `/api/v1/puzzles/progress/active` | Retrieve active unfinished puzzle progress |
| GET | `/api/v1/puzzles/{puzzle_id}/progress` | Retrieve progress for a puzzle |
| POST | `/api/v1/players/guest` | Register a guest device |
| GET | `/api/v1/players/device` | Retrieve device information |
| POST | `/api/v1/players/link` | Link a guest device to an account |
| GET | `/api/v1/players/me` | Retrieve authenticated player information |
| POST | `/api/v1/access-codes` | Create an access code |
| GET | `/api/v1/access-codes` | List owned access codes |
| POST | `/api/v1/access-codes/{code_id}/refresh` | Refresh an access code |
| POST | `/api/v1/access-codes/{code_id}/revoke` | Revoke an access code |

Additional endpoints support authentication, access-code activation, wallet operations, and payment processing.

For the complete request and response schemas, use the Swagger documentation:

```text
/docs
```

Do not assume that an endpoint exists solely because it appears in frontend code or an older project document. The FastAPI route definitions and OpenAPI specification are the source of truth.

## 10. Puzzle Generation Example

Generate a puzzle using a category:

```http
POST /api/v1/puzzles/generate
```

Example request:

```json
{
  "category_id": "YOUR_CATEGORY_ID",
  "difficulty": "easy",
  "language": "en",
  "title": "Technology Starter"
}
```

Generate a puzzle using an explicit word list:

```json
{
  "words": [
    "ROBOTICS",
    "SCIENCE",
    "PLANET",
    "PYTHON",
    "MATH"
  ],
  "difficulty": "easy",
  "seed": 42
}
```

The optional seed makes a generated layout reproducible for testing.

Puzzle creation is subject to the backend's billing and access rules. A valid `Idempotency-Key` is required for metered puzzle creation.

## 11. Billing and Idempotency

Puzzle creation is controlled by backend-side billing logic.

The backend checks the applicable access method before creating a chargeable puzzle.

The general access priority is:

1. Active Shared Wallet access.
2. Available free plays.
3. Available prepaid access-code credits.
4. The player's personal wallet.

The exact applicable access conditions are enforced server-side.

The backend uses idempotency protection to prevent duplicate puzzle creation and repeated billing when a client retries a request.

The request must include an `Idempotency-Key` header for metered puzzle creation.

Unfinished puzzle resume and progress retrieval must not create a new charge.

Never implement wallet deductions exclusively in the frontend.

## 12. Automated Tests

Run the complete test suite:

```bash
pytest -q
```

Run a specific test module:

```bash
pytest -q tests/test_shared_wallet.py
```

Check Python syntax:

```bash
python -m compileall -q app tests
```

Tests should cover, where applicable:

- Puzzle generation.
- Eight-direction word placement.
- Word-selection validation.
- Guest-device registration.
- Account linking.
- Free-play accounting.
- Wallet calculations.
- Idempotent puzzle creation.
- Persistent puzzle progress.
- Access-code activation and usage.
- Shared Wallet membership limits.
- Shared Wallet billing.
- Code refresh and revocation.
- Payment notification handling.

Automated tests are important, but they do not replace end-to-end testing against the deployed API and frontend.

## 13. Security Considerations

The backend is responsible for enforcing all important application rules.

Important security requirements:

- Never expose puzzle answer coordinates through public puzzle responses.
- Never trust frontend wallet balances or billing calculations.
- Verify Firebase bearer tokens on protected operations.
- Associate authenticated requests with the correct player.
- Protect guest devices using their device tokens.
- Store device-token hashes rather than raw device tokens.
- Store access-code hashes rather than reusable plaintext codes.
- Enforce access-code ownership and permissions.
- Prevent unauthorised access to another player's wallet or progress.
- Enforce membership limits on the server.
- Validate PayFast notifications before crediting wallets.
- Use idempotency to protect against duplicate charges.
- Validate all user-provided data.
- Add appropriate rate limiting and abuse protection to public endpoints.

Category and word-management operations must not be exposed as unrestricted public administrative functionality. Administrative authentication and authorisation must protect these operations.

## 14. Production Deployment

The production backend runs on Google Cloud Run.

| Setting | Value |
|---|---|
| GCP project | `safelink-517203` |
| Cloud Run service | `wordquest-backend` |
| Region | `europe-west1` |
| Production API | `https://wordquest-backend-kxw7ede3qa-ew.a.run.app` |
| Database | Neon PostgreSQL |
| Secret management | Google Cloud Secret Manager |
| Frontend | `https://wordquest2.netlify.app` |

The backend uses environment configuration and Secret Manager for sensitive production settings.

Do not commit:

- `.env` files.
- Firebase private credentials.
- PayFast secrets.
- Database passwords.
- Access-code secrets.
- API keys or other credentials.

Production deployment must preserve the correct CORS configuration for the frontend.

The production database must use Alembic migrations, with automatic table creation disabled.

### Production health check

```bash
curl https://wordquest-backend-kxw7ede3qa-ew.a.run.app/health
```

Expected response:

```json
{
  "status": "ok",
  "service": "wordquest-api",
  "version": "0.2.0"
}
```

## 15. Development Guidelines

When changing the backend:

1. Inspect the existing models, schemas, routers, and tests before editing.
2. Keep business rules in the backend rather than relying on frontend enforcement.
3. Add or update Pydantic schemas when API contracts change.
4. Add Alembic migrations for database schema changes.
5. Add tests for new functionality and important edge cases.
6. Run syntax checks and relevant tests before committing.
7. Run the full test suite before production deployment.
8. Check the frontend API contract when changing request or response structures.
9. Avoid unrelated file changes in commits.
10. Never expose production secrets in logs, source code, or Git.

Changes involving billing, wallet balances, access codes, or payments require particular care because incorrect behaviour can result in financial loss or unauthorised usage.

## 16. Current Development Status

The backend has progressed beyond the original puzzle-engine milestone.

Implemented areas include:

- FastAPI application and versioned routes.
- Eight-direction puzzle generation.
- Server-side selection validation.
- Player and guest-device management.
- Firebase account linking.
- Free-play and wallet accounting.
- Token-based puzzle billing.
- PayFast payment processing.
- Prepaid access codes.
- Persistent unfinished puzzle progress.
- Idempotent puzzle creation.
- Shared Wallet access and membership management.

The Shared Wallet backend implementation has automated tests, and the full backend test suite was verified with **106 passing tests** following that implementation.

Production deployment was also verified through the Cloud Run health endpoint and startup logs.

Manual end-to-end testing of the complete owner/member Shared Wallet workflow should still be performed against the production frontend and backend. Automated tests do not establish that every real-user interaction works correctly.

## 17. Repositories

**Frontend**

https://github.com/Abiton198/wordquest_frontend

**Backend**

https://github.com/Abiton198/wordquest_backend

**Production frontend**

https://wordquest2.netlify.app

**Production API**

https://wordquest-backend-kxw7ede3qa-ew.a.run.app

---

WordQuest's backend is the authoritative source for player identity, puzzle progress, access permissions, wallet balances, billing, and payment verification. The frontend should display and interact with these services without independently overriding their business rules.
