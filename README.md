# WordQuest API — Milestone 1

Backend foundation and eight-direction word-search engine for WordQuest.

## Included

- FastAPI application with versioned `/api/v1` routes.
- SQLAlchemy 2 models for categories, subcategories, words, puzzles and puzzle words.
- PostgreSQL configuration (SQLite fallback for local tests).
- Dynamic puzzle generation from an explicit word list or approved category words.
- Prepared puzzle creation endpoint.
- All eight straight-line directions, including reverse directions.
- Secure-by-default puzzle response: answer coordinates are not returned by public puzzle endpoints.
- Server-side selection validation.
- Automated puzzle-engine tests.

## 1. Setup

Use Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
```

For a quick local run, the default SQLite fallback is sufficient. To use PostgreSQL, set `DATABASE_URL` in `.env`:

```env
DATABASE_URL=postgresql+psycopg://wordquest:YOUR_PASSWORD@localhost:5432/wordquest
```

Create the PostgreSQL database before starting the API.

## 2. Run the API

From the `wordquest` project directory:

```bash
uvicorn app.main:app --reload
```

- API: http://127.0.0.1:8000
- Swagger documentation: http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/health

In development, `AUTO_CREATE_TABLES=true` creates missing tables automatically. Production deployments must use Alembic migrations rather than automatic table creation.

## 3. Load starter demo content

After starting the API once or applying migrations, run:

```bash
python -m scripts.seed_demo
```

This inserts five sample categories with starter word lists. It is development content, not a complete production word bank.

## 4. Run tests

```bash
pytest -q
```

## 5. Example API workflow

### Create a category

`POST /api/v1/categories`

```json
{
  "name": "Technology",
  "slug": "technology",
  "description": "Computers, AI, robotics and inventions",
  "icon": "cpu",
  "language": "en"
}
```

Copy the returned category `id`.

### Add words to the category

`POST /api/v1/categories/words`

```json
{
  "category_id": "YOUR_CATEGORY_ID",
  "word": "ROBOTICS",
  "definition": "The design and use of robots",
  "language": "en",
  "difficulty": "medium"
}
```

Add at least five suitable words for an Easy puzzle, ten for Medium, or fifteen for Hard. The current milestone's generator accepts a maximum of 8, 15 and 25 words respectively.

### Generate a dynamic puzzle from a category

`POST /api/v1/puzzles/generate`

```json
{
  "category_id": "YOUR_CATEGORY_ID",
  "difficulty": "easy",
  "language": "en",
  "title": "Technology Starter"
}
```

### Generate a puzzle from an explicit word list

`POST /api/v1/puzzles/generate`

```json
{
  "words": ["ROBOTICS", "SCIENCE", "PLANET", "PYTHON", "MATH"],
  "difficulty": "easy",
  "seed": 42
}
```

The optional `seed` makes a generated layout reproducible for testing. Omit it for random layouts.

### Validate a selection

`POST /api/v1/puzzles/{puzzle_id}/validate`

```json
{
  "start_row": 2,
  "start_col": 1,
  "end_row": 2,
  "end_col": 7
}
```

Rows and columns are zero-based. Dragging from either endpoint is accepted.

## 6. Current milestone boundaries

This is the first backend milestone, not the complete commercial platform. The following are intentionally reserved for subsequent milestones:

- Guest session issuance and five-completed-puzzle enforcement.
- User authentication and account linking.
- Persistent game attempts and duplicate-found-word tracking.
- Subscription plans, payment providers and webhooks.
- Full admin authentication and role-based permissions.
- Production Alembic migration history and deployment automation.
- Frontend game grid and pointer-event interaction.

The category and word write endpoints are development/admin scaffolding at this stage. Do not expose them publicly in production until administrator authentication and authorization are added.

## 7. Important implementation notes

- The first grid alphabet is English A–Z. Phrase spaces and punctuation are removed from the grid representation.
- The puzzle response returns the visible grid and word list, but not answer coordinates.
- The validation endpoint checks selections against stored answer endpoints. Persistent attempt state and duplicate prevention will be added with the gameplay-session milestone.
- Add rate limiting and authenticated guest-session context before public launch.
