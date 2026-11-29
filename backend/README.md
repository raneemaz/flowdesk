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

## Test

```bash
FLASK_ENV=testing ./.venv/Scripts/python.exe -m pytest
```
