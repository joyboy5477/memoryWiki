"""Thin OpenAI wrapper. All prompt content lives in app/prompts/.

Set OPENAI_API_KEY=fake to run a deterministic offline stub instead of the
real API — used by the e2e tests and the zero-setup `docker compose up` demo.
"""
import json
import logging

from openai import OpenAI
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import settings
from app.models import utcnow
from app.prompts.extract import EXTRACT_SCHEMA, EXTRACT_SYSTEM, EXTRACT_USER_TEMPLATE, render_transcript
from app.prompts.merge import MERGE_SYSTEM, MERGE_USER_TEMPLATE

logger = logging.getLogger(__name__)

FAKE_KEY = "fake"


class LlmError(RuntimeError):
    pass


def is_fake() -> bool:
    return settings.openai_api_key.strip().lower() == FAKE_KEY


def _client() -> OpenAI:
    if not settings.openai_api_key:
        raise LlmError("OPENAI_API_KEY is not set. Copy .env.example to .env and add your key.")
    return OpenAI(api_key=settings.openai_api_key)


@retry(
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=1, min=1, max=10),
    retry=retry_if_exception_type(json.JSONDecodeError),
    reraise=True,
)
def extract_memories(transcript_id: str, content: dict, existing_paths: list[str] | None = None) -> list[dict]:
    """Phase 1: transcript -> [{"path", "facts", "confidence"}, ...].

    existing_paths is the current memory tree: the prompt instructs the model to
    file facts into existing paths (entity consistency) over inventing new ones.
    """
    if is_fake():
        return _fake_extract(content)
    listing = "\n".join(f"- {p}" for p in existing_paths) if existing_paths else "(none yet)"
    resp = _client().chat.completions.create(
        model=settings.openai_model,
        messages=[
            {"role": "system", "content": EXTRACT_SYSTEM},
            {
                "role": "user",
                "content": EXTRACT_USER_TEMPLATE.format(
                    existing_paths=listing,
                    transcript_id=transcript_id,
                    transcript_text=render_transcript(content),
                ),
            },
        ],
        response_format={"type": "json_schema", "json_schema": EXTRACT_SCHEMA},
        temperature=0.1,
    )
    data = json.loads(resp.choices[0].message.content)
    memories = data.get("memories", [])
    usage = resp.usage
    logger.info(
        "Extracted %d candidate memory groups from %s (model=%s, tokens=%s)",
        len(memories), transcript_id, settings.openai_model,
        usage.total_tokens if usage else "?",
    )
    return memories


def merge_file(
    path: str,
    transcript_id: str,
    facts: list[str],
    existing_body: str,
    siblings: list[str] | None = None,
    unconfirmed: bool = False,
) -> str:
    """Phase 2: merge new facts into the existing file body, return updated body.

    siblings = other files this transcript touched (for cross-links);
    unconfirmed = facts were implied rather than stated (medium confidence).
    """
    if is_fake():
        return _fake_merge(path, transcript_id, facts, existing_body)
    facts_block = "\n".join(f"- {f}" for f in facts)
    resp = _client().chat.completions.create(
        model=settings.openai_model,
        messages=[
            {"role": "system", "content": MERGE_SYSTEM},
            {
                "role": "user",
                "content": MERGE_USER_TEMPLATE.format(
                    path=path,
                    today=utcnow().date().isoformat(),
                    siblings="\n".join(f"- {s}" for s in siblings) if siblings else "(none)",
                    transcript_id=transcript_id,
                    confidence_note=" (UNCONFIRMED — implied, not stated)" if unconfirmed else "",
                    facts=facts_block,
                    existing_body=existing_body or "(empty)",
                ),
            },
        ],
        temperature=0.1,
    )
    body = (resp.choices[0].message.content or "").strip()
    if not body:
        raise LlmError(f"Merge for {path} returned empty content.")
    # Defensive: strip accidental code fences
    if body.startswith("```"):
        body = body.strip("`").lstrip("markdown").strip()
    return body


# -- offline stub (OPENAI_API_KEY=fake) ---------------------------------------

_FAKE_MIN_CHARS = 40  # user messages shorter than this are treated as small talk


def _fake_extract(content: dict) -> list[dict]:
    logger.warning("FAKE LLM mode: returning stub memories. Set a real OPENAI_API_KEY in .env.")
    facts = [
        m["content"].strip()
        for m in content.get("messages", [])
        if m.get("role") == "user" and len(m.get("content", "").strip()) >= _FAKE_MIN_CHARS
    ]
    if not facts:
        return []
    return [{"path": "people/user/profile.md", "facts": facts, "confidence": "medium"}]


def _fake_merge(path: str, transcript_id: str, facts: list[str], existing_body: str) -> str:
    lines = [ln for ln in (existing_body or "").splitlines() if ln.strip()]
    if not any(ln.startswith("# ") for ln in lines):
        title = path.rsplit("/", 1)[-1].removesuffix(".md").replace("-", " ").title()
        lines = [f"# {title}", "> Summary: Facts collected by the offline fake LLM."] + lines
    lines += [f"- {fact} (source: {transcript_id})" for fact in facts]
    return "\n".join(lines)
