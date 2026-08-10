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
- `store_name` — optional display name for the vendor's store

Response includes structured extraction JSON and the saved transaction.

### Get an auth token

```bash
python manage.py drf_create_token <username>
```

## Stack

- Django + Django REST Framework
- Pydantic schema for structured extraction
- Anthropic Claude (vision) for receipt parsing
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
