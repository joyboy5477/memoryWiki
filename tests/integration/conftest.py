"""Integration fixtures: real Postgres + real MinIO (LLM always mocked).

Start the backing services with:
    docker compose up -d postgres minio minio-init
Tests auto-skip when the services aren't reachable.
"""
import uuid

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import SessionLocal, engine, init_db
from app.main import app
from app.services.storage import MemoryStore, get_store

TEST_BUCKET = "memories-test"


def _postgres_up() -> bool:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def _minio_up() -> bool:
    try:
        store = MemoryStore(bucket=TEST_BUCKET)
        try:
            store.client.head_bucket(Bucket=TEST_BUCKET)
        except ClientError:
            store.client.create_bucket(Bucket=TEST_BUCKET)
        return True
    except (EndpointConnectionError, ClientError, Exception):
        return False


@pytest.fixture(scope="session", autouse=True)
def require_services():
    if not _postgres_up():
        pytest.skip("Postgres not reachable — run: docker compose up -d postgres minio minio-init")
    if not _minio_up():
        pytest.skip("MinIO not reachable — run: docker compose up -d postgres minio minio-init")
    init_db()


@pytest.fixture
def db_session():
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture(autouse=True)
def clean_tables(require_services):
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE jobs, transcripts"))
    yield


@pytest.fixture
def test_store():
    store = MemoryStore(bucket=TEST_BUCKET)
    _purge(store)
    yield store
    _purge(store)


def _purge(store: MemoryStore) -> None:
    for obj in store.list_all(""):
        store.client.delete_object(Bucket=store.bucket, Key=obj.key)


@pytest.fixture
def client(test_store):
    app.dependency_overrides[get_store] = lambda: test_store
    yield TestClient(app)
    app.dependency_overrides.clear()


def unique_transcript(text_content: str | None = None) -> dict:
    """Each call yields content with a distinct hash (tests run against a shared DB)."""
    return {
        "messages": [
            {"role": "user", "content": text_content or f"Something memorable {uuid.uuid4()}"}
        ],
        "metadata": {"test": True},
    }
