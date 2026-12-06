# Sentinel Echo. Needs Python 3.11+, Node 20+ and a Postgres with pgvector (DATABASE_URL).
PY ?= python3
export PYTHONPATH := backend

.PHONY: install dev-api dev-web test eval build screenshots

install:
	$(PY) -m pip install -r requirements.txt -r requirements-dev.txt
	cd frontend && npm ci

dev-api:
	$(PY) -m uvicorn sentinel.main:app --reload --port 8000

dev-web:
	cd frontend && npm run dev

test:
	$(PY) -m pytest -q backend/tests

eval:
	$(PY) -m sentinel.evaluate --out docs/EVALUATION.md

build:
	cd frontend && npm run build
