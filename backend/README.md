# FlowDesk Backend

## Setup

```bash
cd backend
py -3.12 -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
./.venv/Scripts/python.exe -m flask --app wsgi db upgrade
```

## Run

```bash
FLASK_ENV=development ./.venv/Scripts/python.exe -m flask --app wsgi run
```

AI features need a Celery worker (both AI queues) and Beat, with Redis running:

```bash
./.venv/Scripts/python.exe -m celery -A app.celery_app.celery_app worker -Q ai_interactive,ai_scheduled --concurrency=2
./.venv/Scripts/python.exe -m celery -A app.celery_app.celery_app beat
```

## Test

```bash
FLASK_ENV=testing ./.venv/Scripts/python.exe -m pytest
```
