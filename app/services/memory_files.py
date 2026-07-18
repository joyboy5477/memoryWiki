"""Memory-file format helpers: YAML frontmatter + idempotent re-processing.

File layout on disk:

    ---
    path: people/joyboy/profile.md
    updated_at: 2026-07-06T10:00:00Z
    source_transcripts: [abc, def]
    ---
    # Joyboy — Profile
    > Summary: ...

    - fact (source: abc)
"""
import re

import frontmatter

from app.models import utcnow


def compose(path: str, body: str, source_transcripts: list[str]) -> str:
    post = frontmatter.Post(
        body,
        schema_version=1,  # lets the file format evolve without guessing
        path=path,
        updated_at=utcnow().isoformat(),
        source_transcripts=sorted(set(source_transcripts)),
    )
    return frontmatter.dumps(post) + "\n"


def parse(raw: str) -> tuple[dict, str]:
    """Returns (metadata, body)."""
    post = frontmatter.loads(raw)
    return dict(post.metadata), post.content


def strip_transcript_facts(body: str, transcript_id: str) -> str:
    """Remove facts sourced ONLY from `transcript_id`.

    Makes re-processing idempotent: a retried job first removes its own prior
    contributions, then re-merges — no duplicated lines on retry.
    Lines citing multiple transcripts just drop this id from the citation.
    """
    out_lines = []
    for line in body.splitlines():
        m = re.search(r"\(source:\s*([^)]+)\)", line)
        if not m:
            out_lines.append(line)
            continue
        sources = [s.strip() for s in m.group(1).split(",")]
        if transcript_id not in sources:
            out_lines.append(line)
            continue
        remaining = [s for s in sources if s != transcript_id]
        if remaining:
            new_citation = f"(source: {', '.join(remaining)})"
            out_lines.append(line[: m.start()] + new_citation + line[m.end():])
        # else: drop the line entirely (this transcript was its only source)
    return "\n".join(out_lines)
