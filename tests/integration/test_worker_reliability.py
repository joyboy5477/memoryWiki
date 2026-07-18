"""Worker reliability against real Postgres: retries, dead-letter, stale reclaim, full processing."""
from datetime import timedelta

import pytest

from app import worker
from app.config import settings
from app.models import Job, JobStatus, MemoryStatus, Transcript, utcnow
from app.services import queue
from tests.integration.conftest import unique_transcript

pytestmark = pytest.mark.integration


def _seed_job(session) -> tuple[Transcript, Job]:
    content = unique_transcript()
    transcript = Transcript(content=content, content_hash=content["messages"][0]["content"][-36:])
    session.add(transcript)
    session.flush()
    job = Job(transcript_id=transcript.id)
    session.add(job)
    session.commit()
    return transcript, job


def _force_due(session, job: Job) -> None:
    job.run_after = utcnow()
    session.commit()


def test_failure_retries_with_backoff_then_dead_letters(db_session, monkeypatch):
    transcript, job = _seed_job(db_session)

    def boom(transcript_id, content, store=None):
        raise RuntimeError("LLM exploded")

    monkeypatch.setattr(worker, "process_transcript", boom)

    for attempt in range(1, settings.job_max_attempts + 1):
        assert worker.run_once() is True
        db_session.expire_all()
        job = db_session.get(Job, job.id)
        assert job.attempts == attempt
        assert "LLM exploded" in job.last_error
        if attempt < settings.job_max_attempts:
            assert job.status == JobStatus.pending.value
            assert job.run_after > utcnow()  # backed off into the future
            _force_due(db_session, job)

    assert job.status == JobStatus.failed.value  # dead-lettered
    db_session.refresh(transcript)
    assert transcript.memory_status == MemoryStatus.failed.value
    assert worker.run_once() is False  # dead-lettered job is never re-claimed


def test_success_marks_done(db_session, monkeypatch, test_store):
    transcript, job = _seed_job(db_session)
    monkeypatch.setattr(worker, "process_transcript", lambda tid, content, store=None: [])

    assert worker.run_once() is True
    db_session.expire_all()
    assert db_session.get(Job, job.id).status == JobStatus.done.value
    assert db_session.get(Transcript, transcript.id).memory_status == MemoryStatus.done.value


def test_stale_processing_job_is_reclaimed(db_session):
    _, job = _seed_job(db_session)
    job.status = JobStatus.processing.value
    job.attempts = 1
    job.updated_at = utcnow() - timedelta(seconds=settings.job_stale_after_seconds + 60)
    db_session.commit()

    reclaimed = queue.claim_next_job(db_session)
    assert reclaimed is not None and reclaimed.id == job.id
    assert reclaimed.attempts == 2
    assert reclaimed.status == JobStatus.processing.value


def test_fresh_processing_job_is_not_reclaimed(db_session):
    _, job = _seed_job(db_session)
    job.status = JobStatus.processing.value
    job.updated_at = utcnow()
    db_session.commit()

    assert queue.claim_next_job(db_session) is None


def test_stale_job_on_final_attempt_is_dead_lettered(db_session):
    """Worker died mid-job with no attempts left: fail it, don't hang forever."""
    transcript, job = _seed_job(db_session)
    job.status = JobStatus.processing.value
    job.attempts = settings.job_max_attempts
    job.updated_at = utcnow() - timedelta(seconds=settings.job_stale_after_seconds + 60)
    db_session.commit()

    assert queue.claim_next_job(db_session) is None  # not reclaimed...
    db_session.expire_all()
    job = db_session.get(Job, job.id)
    assert job.status == JobStatus.failed.value  # ...but dead-lettered
    assert "final attempt" in job.last_error
    assert db_session.get(Transcript, transcript.id).memory_status == MemoryStatus.failed.value
