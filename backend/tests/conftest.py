"""Tests run against a real Postgres with pgvector (TEST_DATABASE_URL). The schema is rebuilt once per run."""
import os
import sys

import pytest

URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/soe_test")
os.environ["DATABASE_URL"] = URL
os.environ.setdefault("SESSION_SECRET", "test-secret-" + "x" * 40)
for k in ("LLM_API_KEY", "EMBEDDING_API_KEY", "RERANK_API_KEY", "VERCEL"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sentinel import db, ingest, seed  # noqa: E402
from sentinel.config import reset_settings  # noqa: E402

reset_settings()


@pytest.fixture(scope="session", autouse=True)
def database():
    import psycopg

    with psycopg.connect(URL, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS public CASCADE")
        c.execute("CREATE SCHEMA public")
    db.reset_pool()
    db.migrate()
    seed.seed()
    while ingest.tick(budget_s=60)["pending"]:
        pass
    yield


@pytest.fixture(scope="session")
def client(database):
    from fastapi.testclient import TestClient

    from sentinel.main import app

    return TestClient(app)


def login(client, username: str):
    from fastapi.testclient import TestClient

    from sentinel.main import app

    c = TestClient(app)
    r = c.post("/api/auth/login", json={"username": username, "password": "sentinel2026"})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def as_user(client):
    return lambda name: login(client, name)


def kb_id(name: str) -> str:
    return db.scalar("SELECT id::text FROM knowledge_bases WHERE name = %s", (name,))
