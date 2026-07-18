import hashlib
import json
import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import errors
from app.config import settings
from app.db import get_session
from app.models import Job, Transcript
from app.schemas import TranscriptIn, TranscriptOut

router = APIRouter(prefix="/transcripts", tags=["transcripts"])


def content_hash(content: dict) -> str:
    """Stable hash of transcript content — used for idempotent ingestion."""
    canonical = json.dumps(content, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


@router.post("", status_code=201, response_model=TranscriptOut)
def ingest_transcript(
    body: TranscriptIn, response: Response, session: Session = Depends(get_session)
) -> TranscriptOut:
    try:
        content = body.normalized()
    except ValueError as e:
        raise errors.bad_request(str(e), code="invalid_transcript")

    total_chars = sum(len(m["content"]) for m in content["messages"])
    if total_chars > settings.max_transcript_chars:
        raise errors.bad_request(
            f"Transcript too large ({total_chars} chars, max {settings.max_transcript_chars}).",
            code="transcript_too_large",
        )

    digest = content_hash(content)

    # Idempotent ingestion: same content -> same transcript, no duplicate job.
    existing = session.scalar(select(Transcript).where(Transcript.content_hash == digest))
    if existing:
        response.status_code = 200  # dedupe hit: nothing was created
        return _to_out(existing, include_content=False)

    transcript = Transcript(content=content, content_hash=digest)
    session.add(transcript)
    session.flush()  # assign transcript.id

    # Atomic enqueue: the job is inserted in the SAME transaction as the
    # transcript, so a stored transcript can never be missing its job.
    session.add(Job(transcript_id=transcript.id))
    try:
        session.commit()
    except IntegrityError:
        # Race: an identical transcript committed between our dedupe check and
        # this commit. The unique content_hash keeps the outcome correct —
        # return the winner's row, exactly like a sequential duplicate.
        session.rollback()
        existing = session.scalar(select(Transcript).where(Transcript.content_hash == digest))
        if existing is None:
            raise
        response.status_code = 200
        return _to_out(existing, include_content=False)

    return _to_out(transcript, include_content=False)


@router.get("/{transcript_id}", response_model=TranscriptOut)
def get_transcript(transcript_id: str, session: Session = Depends(get_session)) -> TranscriptOut:
    try:
        tid = uuid.UUID(transcript_id)
    except ValueError:
        raise errors.bad_request("Invalid transcript id (must be a UUID).", code="invalid_id")

    transcript = session.get(Transcript, tid)
    if transcript is None:
        raise errors.not_found(f"Transcript {transcript_id} not found.")
    return _to_out(transcript, include_content=True)


def _to_out(t: Transcript, include_content: bool) -> TranscriptOut:
    return TranscriptOut(
        id=str(t.id),
        memory_status=t.memory_status,
        created_at=t.created_at.isoformat(),
        content=t.content if include_content else None,
    )
