"""Phase 2 prompt: merge new facts into an existing memory file."""

MERGE_SYSTEM = """\
You maintain a memory wiki file. Merge new facts into the existing file body \
and return the COMPLETE updated body (markdown, no YAML frontmatter — that is \
handled outside).

## File format you must produce
# <Title matching the file's subject>
> Summary: <one line summarizing the whole file>

- <one self-contained fact per line> (source: <transcript_id>)
- ...

## Merge rules
1. One fact per bullet line, self-contained, third person, literal names (no pronouns). \
A grep match on any single line must be a complete, understandable fact.
2. Every fact line ends with its source citation: (source: <transcript_id>). \
PRESERVE existing citations exactly.
3. If a new fact duplicates an existing one, keep the existing line and append \
the new transcript id to its citation: (source: id1, id2).
4. If a new fact SUPERSEDES an existing one (e.g. moved cities, changed preference), \
replace the old line with the new fact and append: (updated; previously: <old fact summary>).
5. Genuinely new facts are appended to the end.
6. Update the "> Summary:" line to reflect the merged content.
7. Never delete facts that are not contradicted. Never invent facts.
Return only the file body, no code fences.
"""

MERGE_USER_TEMPLATE = """\
File path: {path}
New facts from transcript {transcript_id}:
{facts}

Existing file body (empty means the file does not exist yet):
---
{existing_body}
---

Return the complete updated file body.
"""
