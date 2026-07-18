"""Transcript -> memories pipeline (runs inside the worker).

Two phases:
1. Extract: one LLM call turns the transcript into candidate memories,
   each targeting a semantic file path (people/, topics/, decisions/, tasks/).
2. Merge: for each target file, read the existing version from object storage,
   strip any facts this transcript contributed before (idempotent retries),
   then ask the LLM to merge-with-supersede and write the result back.

Between the phases, deterministic entity routing: a fact that mentions a
person with a known file is ALSO routed to that person's profile, so their
file gets a merge (and stale lines get superseded) even when the extractor
filed the fact under a topic. Plain text matching is sufficient because the
writing rules force literal names into every fact line.

Also writes transcripts/<id>.md — a provenance index of what this transcript touched.
"""
import logging
import re

from app.services import llm, memory_files, paths
from app.services.storage import MemoryStore

logger = logging.getLogger(__name__)

ALLOWED_ROOTS = ("people/", "topics/", "decisions/", "tasks/")


def process_transcript(transcript_id: str, content: dict, store: MemoryStore | None = None) -> list[str]:
    """Generate/update memory files for a transcript. Returns touched paths."""
    store = store or MemoryStore()

    # Tree-aware extraction: show the model what already exists so the same
    # entity always lands in the same file ("Sarah from payments" -> sarah-chen).
    existing = _semantic_paths(store)
    candidates = llm.extract_memories(transcript_id, content, existing_paths=existing)
    candidates = [c for c in candidates if _valid_candidate(c)]

    # Group by target path. The model may emit the same file twice in one
    # response; merging per-candidate would let the second merge's idempotency
    # stripping delete the first one's just-written facts. One merge per file.
    grouped: dict[str, dict] = {}
    for candidate in candidates:
        path = paths.normalize(candidate["path"])
        group = grouped.setdefault(path, {"facts": [], "confidences": []})
        for fact in candidate["facts"]:
            fact = fact.strip()
            if fact and fact not in group["facts"]:
                group["facts"].append(fact)
        group["confidences"].append(candidate.get("confidence"))

    _route_person_mentions(grouped, existing)
    candidate_paths = list(grouped)

    touched: list[str] = []
    for path, group in grouped.items():
        facts = group["facts"]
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

        merged_body = llm.merge_file(
            path,
            transcript_id,
            facts,
            body,
            siblings=[p for p in candidate_paths if p != path],
            unconfirmed=all(c == "medium" for c in group["confidences"]),
        )
        store.write(path, memory_files.compose(path, merged_body, sources + [transcript_id]))
        touched.append(path)
        logger.info("Wrote %s (%d new facts)", path, len(facts))

    _write_provenance(store, transcript_id, touched)
    _rebuild_index(store)
    return touched


def _route_person_mentions(grouped: dict, existing_paths: list[str]) -> None:
    """Also route facts to the profiles of known people they mention.

    Conservative on purpose: a person matches only when EVERY word of their
    slug appears in the fact ("sarah-chen" needs both "Sarah" and "Chen"),
    and the generic "user" slug never matches. Mutates `grouped` in place.
    """
    slugs: set[str] = set()
    for path in list(existing_paths) + list(grouped):
        parts = path.split("/")
        if parts[0] == "people" and len(parts) >= 2 and parts[1] != "user":
            slugs.add(parts[1])

    for slug in slugs:
        profile = f"people/{slug}/profile.md"
        tokens = [re.compile(rf"\b{re.escape(tok)}\b", re.IGNORECASE) for tok in slug.split("-")]
        for path, group in list(grouped.items()):
            if path == profile:
                continue
            for i, fact in enumerate(group["facts"]):
                if all(tok.search(fact) for tok in tokens):
                    target = grouped.setdefault(profile, {"facts": [], "confidences": []})
                    if fact not in target["facts"]:
                        target["facts"].append(fact)
                        target["confidences"].append(group["confidences"][min(i, len(group["confidences"]) - 1)])
                        logger.info("Routed fact mentioning %r to %s", slug, profile)


def _semantic_paths(store: MemoryStore, limit: int = 200) -> list[str]:
    """Current memory files (excluding provenance/index) — the extractor's map."""
    return [f.key for f in store.list_all("") if f.key.startswith(ALLOWED_ROOTS)][:limit]


def _rebuild_index(store: MemoryStore) -> None:
    """index.md — auto-generated table of contents: every file + its summary line.

    Deterministic code, no LLM call; regenerated after every transcript so
    `cat index.md` always answers "what does this store know?".
    """
    lines = ["# Memory index", "", "One line per memory file. Open any file with cat; search with grep.", ""]
    for key in _semantic_paths(store, limit=10_000):
        raw = store.read(key)
        if raw is None:
            continue
        _, body = memory_files.parse(raw)
        summary = next(
            (ln.strip().lstrip(">").strip().removeprefix("Summary:").strip()
             for ln in body.splitlines() if ln.strip().startswith("> Summary:")),
            "",
        )
        lines.append(f"- {key} — {summary}")
    store.write("index.md", memory_files.compose("index.md", "\n".join(lines), []))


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
