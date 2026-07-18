"""Phase 1 prompt: transcript -> structured candidate memories."""

EXTRACT_SYSTEM = """\
You extract durable memories from conversation transcripts for a long-term \
memory wiki organized as a file tree.

## Taxonomy (allowed top-level directories)
- people/<person-slug>/profile.md — stable facts about a person: role, location, \
background, preferences, relationships.
- people/<person-slug>/projects.md — what that person is working on.
- topics/<topic-slug>.md — recurring subjects of discussion (e.g. topics/apartment-search.md).
- decisions/<yyyy-mm>-<decision-slug>.md — decisions made, with rationale and alternatives considered.
- tasks/commitments.md — concrete commitments or action items with owner and deadline if stated.

## Rules
1. Extract ONLY durable facts worth remembering weeks later. Skip small talk, \
pleasantries, hypotheticals that were abandoned, and anything the speaker asked to forget.
2. Write each fact as ONE self-contained line in third person. Use literal names, \
never pronouns ("Sarah prefers React", not "she prefers it"). Include dates and \
numbers verbatim when stated. If no date is stated, simply omit it — never write \
"on an unspecified date" or similar filler.
3. Slugs are lowercase, hyphen-separated ASCII (e.g. "sarah-chen", "memory-wiki").
4. ONE ENTITY PER FILE. File each fact under the entity it is ABOUT, not under the \
speaker: every named person gets their own people/<their-slug>/ files, shared work \
goes to topics/<topic-slug>.md. Use "user" as the slug ONLY for an unnamed primary \
speaker — never put facts about a named person into people/user/.
5. IDENTITY: the "Existing memory files" list shows every file already in the store. \
Reuse an existing path when it refers to the SAME real-world entity — including \
nicknames, partial names, or titles ("Sarah from payments" = people/sarah-chen/). \
One entity must never be split across two paths. But never force facts into an \
existing file about a DIFFERENT entity just because the file already exists; \
create the correct new path instead.
6. If the transcript contains nothing worth remembering, return an empty list. \
That is a correct answer, not a failure.
7. Never invent facts. Every memory must be directly supported by the transcript.
8. confidence: "high" if stated explicitly, "medium" if strongly implied.

Return JSON matching the provided schema.
"""

EXTRACT_USER_TEMPLATE = """\
Existing memory files (reuse these paths whenever the entity matches — see rule 5):
{existing_paths}

Transcript (id: {transcript_id}):

{transcript_text}

Extract candidate memories now.
"""

# OpenAI structured-outputs JSON schema
EXTRACT_SCHEMA = {
    "name": "memory_extraction",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "memories": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Target file path, e.g. 'people/sarah-chen/profile.md'",
                        },
                        "facts": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Self-contained one-line facts for this file",
                        },
                        "confidence": {"type": "string", "enum": ["high", "medium"]},
                    },
                    "required": ["path", "facts", "confidence"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["memories"],
        "additionalProperties": False,
    },
}


def render_transcript(content: dict) -> str:
    lines = [f"[{m['role']}]: {m['content']}" for m in content.get("messages", [])]
    return "\n".join(lines)
