"""Transcript -> memories pipeline (runs inside the worker).

Two phases:
1. Extract: one LLM call turns the transcript into candidate memories,
   each targeting a semantic file path (people/, topics/, decisions/, tasks/).
2. Merge: for each target file, read the existing version from object storage,
   strip any facts this transcript contributed before (idempotent retries),
   then ask the LLM to merge-with-supersede and write the result back.

Also writes transcripts/<id>.md — a provenance index of what this transcript touched.
"""
import logging

from app.services import llm, memory_files, paths
from app.services.storage import MemoryStore

logger = logging.getLogger(__name__)

ALLOWED_ROOTS = ("people/", "topics/", "decisions/", "tasks/")


def process_transcript(transcript_id: str, content: dict, store: MemoryStore | None = None) -> list[str]:
    """Generate/update memory files for a transcript. Returns touched paths."""
    store = store or MemoryStore()

    candidates = llm.extract_memories(transcript_id, content)
    candidates = [c for c in candidates if _valid_candidate(c)]

    touched: list[str] = []
    for candidate in candidates:
        path = paths.normalize(candidate["path"])
        facts = [f.strip() for f in candidate["facts"] if f.strip()]
        if not facts:
            continue

        raw = store.read(path)
        if raw is not None:
            meta, body = memory_files.parse(raw)
            sources = list(meta.get("source_transcripts", []))
            # Idempotency: remove this transcript's prior contributions before re-merging.
            body = memory_files.strip_transcript_facts(body, transcript_id)
        else:
            body, sources = "", []

        merged_body = llm.merge_file(path, transcript_id, facts, body)
        store.write(path, memory_files.compose(path, merged_body, sources + [transcript_id]))
        touched.append(path)
        logger.info("Wrote %s (%d new facts)", path, len(facts))

    _write_provenance(store, transcript_id, touched)
    return touched


def _valid_candidate(candidate: dict) -> bool:
    """Guard against LLM output that violates the taxonomy."""
    try:
        path = paths.normalize(candidate.get("path", ""))
    except paths.InvalidPath:
        logger.warning("Dropping candidate with invalid path: %r", candidate.get("path"))
        return False
    if not path.endswith(".md") or not path.startswith(ALLOWED_ROOTS):
        logger.warning("Dropping candidate outside taxonomy: %r", path)
        return False
    return True


def _write_provenance(store: MemoryStore, transcript_id: str, touched: list[str]) -> None:
    """transcripts/<id>.md — lets reviewers trace a transcript to its memories."""
    path = f"transcripts/{transcript_id}.md"
    if touched:
        lines = "\n".join(f"- {p}" for p in touched)
        body = (
            f"# Transcript {transcript_id}\n"
            f"> Summary: This transcript updated {len(touched)} memory file(s).\n\n{lines}"
        )
    else:
        body = (
            f"# Transcript {transcript_id}\n"
            "> Summary: No durable memories were found in this transcript.\n"
        )
    store.write(path, memory_files.compose(path, body, [transcript_id]))
