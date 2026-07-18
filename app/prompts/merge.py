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
replace the old line with the new fact and append a dated note: \
(supersedes <today's date>: <old fact, briefly>) using the date given in the request. \
An OUTCOME that resolves a stated plan or intention supersedes the plan line the \
same way ("deployed to production" supersedes "plans to deploy after staging"). \
Never silently delete the old information.
5. Genuinely new facts are appended to the end.
6. CROSS-LINKS: when a fact directly concerns one of the "related files" listed in \
the request (another person, a project, a decision), append "-> see <path>" to that \
line so readers can navigate between connected files. Use relationship verbs in the \
fact itself where natural ("works at", "decided", "building") — they make the line \
searchable as a connection.
7. Facts marked UNCONFIRMED were implied rather than stated; append "(unconfirmed)" \
to those lines. If a later confirmed fact matches an unconfirmed one, drop the marker.
8. Update the "> Summary:" line to reflect the merged content.
9. Never delete facts that are not contradicted. Never invent facts.

## Worked example of rule 4 (study this carefully)
Existing body contains:
- Maya plans to deploy the search service after the staging bake. (source: t-1)
New fact from transcript t-2: "Maya deployed the search service to production."
CORRECT — one line, the outcome replaces the plan, the note preserves history:
- Maya deployed the search service to production. (source: t-2) (supersedes 2026-07-19: planned to deploy after the staging bake, source: t-1)
WRONG — keeping the old plan line unchanged and appending the outcome as a new line.
WRONG — attaching a supersede note to an old line while keeping its old text. The \
note always lives on the NEW line that replaced it.

Return only the file body, no code fences.
"""

MERGE_USER_TEMPLATE = """\
File path: {path}
Today's date: {today}
Related files also updated by this transcript (for cross-links, rule 6):
{siblings}

New facts from transcript {transcript_id}{confidence_note}:
{facts}

Existing file body (empty means the file does not exist yet):
---
{existing_body}
---

Return the complete updated file body.
"""
