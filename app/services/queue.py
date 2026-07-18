"""Postgres-backed job queue.

Delivery semantics: atomic transactional enqueue (job row is inserted in the
same transaction as the transcript), at-least-once processing, and an
idempotent worker — a retried job rewrites its own output, never duplicates it.

Design notes (why not Redis/Celery):
- Enqueue-with-insert in one transaction means a stored transcript can never
  be missing its job.
- Workers claim jobs with SELECT ... FOR UPDATE SKIP LOCKED, which is safe
  under multiple concurrent workers.
- Retries use exponential backoff via the run_after column; exhausted jobs
  land in status='failed' (dead-letter) with the error recorded.
- Jobs stuck in 'processing' (worker crashed mid-job) are reclaimed after
  job_stale_after_seconds, counting as a normal retry attempt.
"""
import logging
from datetime import timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Job, JobStatus, MemoryStatus, Transcript, utcnow

logger = logging.getLogger(__name__)


def claim_next_job(session: Session) -> Job | None:
    """Atomically claim the next runnable job. Returns None if queue is empty.

    Runnable = pending and due, OR stuck in processing longer than the stale
    timeout (its worker died mid-job) and not out of attempts.
    """
    now = utcnow()
    stale_cutoff = now - timedelta(seconds=settings.job_stale_after_seconds)
    job = session.scalar(
        select(Job)
        .where(
            or_(
                and_(Job.status == JobStatus.pending.value, Job.run_after <= now),
                and_(
                    Job.status == JobStatus.processing.value,
                    Job.updated_at <= stale_cutoff,
                    Job.attempts < settings.job_max_attempts,
                ),
            )
        )
        .order_by(Job.run_after)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    if job.status == JobStatus.processing.value:
        logger.warning("Reclaiming stale job %s (worker likely died mid-job)", job.id)
    job.status = JobStatus.processing.value
    job.attempts += 1
    job.updated_at = utcnow()  # restart the staleness clock for this attempt
    transcript = session.get(Transcript, job.transcript_id)
    if transcript:
        transcript.memory_status = MemoryStatus.processing.value
    session.commit()
    return job


def mark_done(session: Session, job: Job) -> None:
    job.status = JobStatus.done.value
    transcript = session.get(Transcript, job.transcript_id)
    if transcript:
        transcript.memory_status = MemoryStatus.done.value
    session.commit()


def mark_failed(session: Session, job: Job, error: str) -> None:
    """Retry with exponential backoff, or dead-letter after max attempts."""
    job.last_error = error[:4000]
    if job.attempts >= settings.job_max_attempts:
        job.status = JobStatus.failed.value
        transcript = session.get(Transcript, job.transcript_id)
        if transcript:
            transcript.memory_status = MemoryStatus.failed.value
        logger.error("Job %s dead-lettered after %d attempts: %s", job.id, job.attempts, error)
    else:
        job.status = JobStatus.pending.value
        job.run_after = utcnow() + timedelta(seconds=backoff_seconds(job.attempts))
        logger.warning("Job %s failed (attempt %d), retrying: %s", job.id, job.attempts, error)
    session.commit()


def backoff_seconds(attempt: int) -> int:
    """Exponential backoff: base^attempt (5s, 25s, 125s for base=5)."""
    return settings.job_backoff_base_seconds ** attempt
