"""Background worker: polls the job queue and turns transcripts into memories.

Run with: python -m app.worker
"""
import logging
import time

from app.config import settings
from app.db import SessionLocal, init_db
from app.models import Transcript
from app.services import queue
from app.services.pipeline import process_transcript

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("worker")


def run_once() -> bool:
    """Claim and process one job. Returns True if a job was processed."""
    session = SessionLocal()
    try:
        job = queue.claim_next_job(session)
        if job is None:
            return False
        transcript = session.get(Transcript, job.transcript_id)
        if transcript is None:
            queue.mark_failed(session, job, "Transcript missing")
            return True
        logger.info("Processing transcript %s (attempt %d)", transcript.id, job.attempts)
        try:
            process_transcript(str(transcript.id), transcript.content)
            queue.mark_done(session, job)
            logger.info("Transcript %s done", transcript.id)
        except Exception as e:  # noqa: BLE001 — any failure should retry, not crash the worker
            queue.mark_failed(session, job, f"{type(e).__name__}: {e}")
        return True
    finally:
        session.close()


def main() -> None:
    logger.info("Worker starting (poll interval %.1fs)", settings.worker_poll_interval_seconds)
    init_db()
    while True:
        try:
            worked = run_once()
        except Exception:  # e.g. DB hiccup — log and keep polling
            logger.exception("Worker loop error")
            worked = False
        if not worked:
            time.sleep(settings.worker_poll_interval_seconds)


if __name__ == "__main__":
    main()
