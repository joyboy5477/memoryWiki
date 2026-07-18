import uuid

import pytest
from sqlalchemy import func, select

from app.models import Job, Transcript
from tests.integration.conftest import unique_transcript

pytestmark = pytest.mark.integration


def test_ingest_persists_and_enqueues_exactly_one_job(client, db_session):
    resp = client.post("/transcripts", json=unique_transcript())
    assert resp.status_code == 201
    body = resp.json()
    assert body["memory_status"] == "pending"

    tid = uuid.UUID(body["id"])
    assert db_session.get(Transcript, tid) is not None
    job_count = db_session.scalar(select(func.count()).select_from(Job).where(Job.transcript_id == tid))
    assert job_count == 1


def test_duplicate_ingest_returns_same_id_no_second_job(client, db_session):
    payload = unique_transcript()
    first = client.post("/transcripts", json=payload)
    second = client.post("/transcripts", json=payload)

    assert first.status_code == 201
    assert second.status_code == 200  # dedupe hit, nothing created
    assert first.json()["id"] == second.json()["id"]

    total_jobs = db_session.scalar(select(func.count()).select_from(Job))
    assert total_jobs == 1


def test_get_roundtrip_includes_content(client):
    payload = unique_transcript("Joyboy is preparing a take-home assignment about memory systems.")
    tid = client.post("/transcripts", json=payload).json()["id"]

    body = client.get(f"/transcripts/{tid}").json()
    assert body["id"] == tid
    assert body["content"]["messages"] == payload["messages"]
    assert body["memory_status"] in ("pending", "processing", "done")


def test_get_unknown_id_404(client):
    resp = client.get(f"/transcripts/{uuid.uuid4()}")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


def test_get_malformed_id_400(client):
    resp = client.get("/transcripts/not-a-uuid")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_id"


def test_empty_transcript_400(client):
    resp = client.post("/transcripts", json={"metadata": {}})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_transcript"


def test_oversized_transcript_400(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "max_transcript_chars", 50)
    resp = client.post("/transcripts", json=unique_transcript("x" * 100))
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "transcript_too_large"
