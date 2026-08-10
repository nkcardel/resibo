# Resibo — AI bookkeeping for sari-sari stores

**Resibo** helps Filipino micro-entrepreneurs track sales and inventory by photographing receipts.

## MVP scope (v1)

- Flutter mobile app (camera capture) — coming next
- Django backend with receipt photo upload + vision extraction
- Django templates + Tailwind inventory dashboard — coming next

## Backend setup

```bash
cd resibo-backend
python -m venv ../.venv
source ../.venv/bin/activate
pip install -r requirements.txt
cp ../.env.example ../.env
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

## API

### Upload receipt

`POST /api/receipts/upload/`

Headers:

```
Authorization: Token <your-token>
Content-Type: multipart/form-data
```

Body:

- `image` — receipt photo (required)
- `store_id` — optional; which of the vendor's stores to save the transaction to. Defaults to their first/only store, auto-creating one if they have none.
- `store_name` — optional display name to rename the resolved store

Response includes structured extraction JSON and the saved transaction.

### Get an auth token

```bash
python manage.py drf_create_token <username>
```

## Testing

Tests live in `ledger/tests/`, split into two modules:

- `test_unit.py` — Django `TestCase`s covering models, views, and business logic (business logic, permissions, HTTP responses). No browser involved.
- `test_e2e.py` — `LiveServerTestCase`s that drive a real headless Chromium browser via Playwright against the app, for behavior that only exists client-side (row-click navigation, `history.back()`).

```bash
# unit tests only
python manage.py test ledger.tests.test_unit

# e2e tests (one-time setup: pip install -r requirements-dev.txt && playwright install chromium)
DJANGO_ALLOW_ASYNC_UNSAFE=1 python manage.py test ledger.tests.test_e2e

# everything
DJANGO_ALLOW_ASYNC_UNSAFE=1 python manage.py test ledger
```

`DJANGO_ALLOW_ASYNC_UNSAFE=1` is only needed when the e2e tests run — Playwright's sync API's background event loop otherwise trips Django's async-safety guard, even for plain synchronous ORM calls in the same thread.

## Stack

- Django + Django REST Framework
- Pydantic schema for structured extraction
- OpenAI API (vision) for receipt parsing
- SQLite locally; PostgreSQL for production deployment

## Repo layout

| Folder | Contents |
| --- | --- |
| `resibo-backend/` | Django API, models, receipt extraction, Tailwind inventory dashboard |
| `resibo-mobile/` (later) | Flutter app (camera, offline sync) |

```
resibo/
├── resibo-backend/   # Django API + future web dashboard
│   └── ledger/       # models, receipt upload, extraction
└── resibo-mobile/    # Flutter app (phase 2)
```
