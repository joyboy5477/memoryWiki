# Memory Wiki

A service that ingests conversation transcripts, extracts durable "memories" with an LLM, stores them as a navigable file tree in S3-compatible object storage, and exposes unix-style `ls` / `cat` / `grep` REST endpoints over that tree.

## Quick start

```bash
docker compose up --build
```

That's it — no `.env` required. Without an OpenAI key the worker uses a **deterministic offline stub** (`OPENAI_API_KEY=fake`), so the whole pipeline is demoable and testable with zero setup. For real LLM extraction:

```bash
cp .env.example .env   # put your OPENAI_API_KEY in it
docker compose up --build
```

Then, in another terminal:

```bash
python scripts/seed.py        # POSTs sample transcripts, waits, prints ls/grep/cat output
```

Interactive API docs: http://localhost:8000/docs · MinIO console: http://localhost:9001 (minioadmin/minioadmin).
If a port is taken on your machine, override it in `.env` (`API_PORT`, `POSTGRES_PORT`, `MINIO_PORT`).

## API

### Transcripts

| Method | Path | Notes |
|---|---|---|
| `POST` | `/transcripts` | Body: `{"messages": [{"role","content"},...], "metadata": {}}` or `{"text": "..."}`. Returns `201` + id; re-posting identical content returns `200` with the same id (idempotent, no second job). |
| `GET` | `/transcripts/:id` | Returns the transcript plus `memory_status: pending → processing → done | failed`. |

### Memories (unix-style)

| Unix | Endpoint | Example |
|---|---|---|
| `ls` | `GET /memories/ls?path=&recursive=` | `GET /memories/ls?path=people/sarah-chen` |
| `cat` | `GET /memories/cat?path=` | `GET /memories/cat?path=people/sarah-chen/profile.md` |
| `grep` | `GET /memories/grep?pattern=&path=&ignore_case=` | `GET /memories/grep?pattern=stripe&path=people` |

Query-param paths avoid URL-encoding pain with slashes. All errors use one envelope: `{"error": {"code", "message"}}` — `invalid_path`, `invalid_regex`, `is_directory`, `not_found`, `transcript_too_large`, etc. Paths are validated against traversal (`..`), grep validates the regex and skips YAML frontmatter (matches are memories, not metadata).

## Architecture

```
                    ┌──────────────┐
 POST /transcripts →│   FastAPI    │→ insert transcript + enqueue job (one Postgres txn)
 GET  /transcripts  │     API      │
 GET  /memories/*   │              │→ ls/cat/grep read from MinIO
                    └──────────────┘
                           │
                    ┌──────────────┐        ┌─────────┐
                    │   Worker     │──LLM──→│ OpenAI  │
                    │ (poller proc)│        └─────────┘
                    └──────────────┘
                      │          │
                 ┌────────┐ ┌────────┐
                 │Postgres│ │ MinIO  │  memories/ file tree
                 └────────┘ └────────┘
```

Four containers: `api`, `worker`, `postgres`, `minio` (+ a one-shot bucket-init). Same codebase, two entrypoints.

### Background processing: Postgres as the queue

**Delivery semantics: atomic transactional enqueue, at-least-once processing, idempotent worker.**

- The job row is inserted **in the same transaction** as the transcript, so a stored transcript can never be missing its job.
- Workers claim with `SELECT … FOR UPDATE SKIP LOCKED` — safe under concurrent workers.
- Failures retry with exponential backoff (`5s, 25s, 125s`) via a `run_after` column; after 3 attempts the job **dead-letters** into `status=failed` with the error stored, and the transcript shows `memory_status=failed`.
- Jobs stuck in `processing` (worker died mid-job) are **reclaimed** after 10 minutes, counting as a retry attempt.
- Reprocessing is idempotent: before merging, the pipeline strips any facts already citing this transcript id, so a retry rewrites its own output instead of duplicating it.

*Why not Redis/Celery?* Transactional enqueue plus fewer moving parts beats a second datastore at this scale. At high throughput I'd move to SQS/Redis Streams — the queue is isolated in `app/services/queue.py` precisely so that swap stays local.

## Memory design (the interesting part)

### File tree

```
memories/
├── people/<person-slug>/profile.md     # stable facts: role, location, preferences
├── people/<person-slug>/projects.md    # what they're working on
├── topics/<topic-slug>.md              # one file per recurring topic
├── decisions/<yyyy-mm>-<slug>.md       # decisions with rationale
├── tasks/commitments.md                # action items with owner/deadline
└── transcripts/<transcript-id>.md      # provenance: what each transcript touched
```

Stable, semantic paths mean a new transcript **updates** `people/sarah-chen/profile.md` rather than piling up per-transcript dumps — the tree consolidates knowledge like a wiki instead of accumulating logs.

### File format

Markdown with YAML frontmatter (`path`, `updated_at`, `source_transcripts`), then a body written under **grep-first rules**:

```markdown
# Sarah Chen — Profile
> Summary: Payments engineer at Stripe in Seattle.

- Sarah Chen works at Stripe as a payments engineer (source: abc-123)
- Sarah Chen lives in Seattle (source: abc-123, def-456)
```

- **One self-contained fact per line** — a grep match is a complete fact, never a fragment.
- **Inline `(source: <transcript-id>)` citations** — every match is traceable without opening anything.
- **No pronouns, literal names/dates** — obvious search terms actually match.
- **`> Summary:` line per file** — `grep pattern=Summary:` is a table of contents for the whole tree.

### Two-phase pipeline: extract, then merge

1. **Extract** (one LLM call, OpenAI structured outputs, so parsing can't break): transcript → candidate memories `{path, facts[], confidence}` constrained to the taxonomy above. The prompt demands only durable facts (skip small talk and abandoned hypotheticals) and permits an empty result — "nothing worth remembering" is a valid answer, not an error. Candidates whose paths escape the taxonomy are dropped defensively in code (`app/services/pipeline.py`), not trusted from the model.
2. **Merge** (one LLM call per touched file): existing file body + new facts → complete updated body. Rules: dedupe (append the new source id to the existing line's citation), **supersede** contradicted facts (replace, with a `(updated; previously: …)` note), append genuinely new ones, keep all citations.

**Answer to "append, merge, or update?": merge-with-supersede.** Blind append would duplicate; blind update would lose history. Cost: one extra LLM call per touched file — worth it for a tree that stays clean.

Prompts live in `app/prompts/` as versioned code.

## Testing

```bash
make unit           # 45 tests, no services needed (~0.5s)
make services       # start postgres + minio for integration tests
make integration    # 14 tests: real Postgres + MinIO, LLM mocked
make up             # full stack…
make e2e            # …1 test: POST → worker → grep finds the fact
```

The pyramid:

- **Unit** — path traversal/normalization, frontmatter round-trip, idempotent fact-stripping, content-hash stability, backoff math, pipeline logic against an in-memory store with the LLM mocked, and router-level ls/cat/grep tests (store faked via dependency injection): error codes, frontmatter skipping, case sensitivity, traversal rejection.
- **Integration** — against real Postgres and MinIO: ingest→job created, duplicate POST→same id/no second job, retry→backoff→dead-letter, stale-job reclaim, multi-transcript merges landing in the real bucket. Auto-skip when services are down. (They truncate the compose DB — fine locally; CI would use a dedicated instance.)
- **E2E** — full stack over HTTP with the deterministic fake LLM: ingest → poll status → grep finds the fact → provenance file links to the memory file.

## Assumptions

- Single tenant, no auth — this is an internal-style take-home service.
- Transcripts are capped at **80k chars** (~20k tokens: fits gpt-4o-mini's 128k context with headroom). Longer inputs would need the chunk-extract-dedupe strategy described below.
- One worker process. Memory-file writes are read-modify-write on S3; with multiple workers, two jobs touching the same file could race. Scale-out plan: a Postgres advisory lock keyed on the file path around the merge step.
- The extraction model behaves reasonably; its output is still validated (taxonomy, path safety, markdown-only) before anything is written.

## Tradeoffs considered

| Choice | Alternative | Why |
|---|---|---|
| Postgres as queue | Redis/Celery, SQS | Transactional enqueue with the insert; one less service. Swap at scale. |
| Two-phase extract→merge | Single-shot generation | Precise merges + idempotent retries, at the cost of an extra LLM call per file. |
| Markdown + frontmatter | JSON files | `cat` is human-readable and `grep` results are meaningful lines; metadata still machine-readable. |
| Semantic stable paths | Per-transcript files | Consolidates knowledge; requires the merge step — that's the point. |
| Server-side streaming grep | Search index | Simple and correct at this scale; capped at 500 files per query. Index (or S3 Select) when the tree grows. |
| `create_all` on startup | Alembic migrations | Two tables, greenfield. Alembic is the first thing to add if the schema evolves. |

## With more time

- **Prompt eval harness**: fixture transcripts + scored assertions on extraction quality (the deterministic fake-LLM seam makes this straightforward to slot in).
- Per-path advisory locks to allow multiple workers.
- Long-transcript chunking (extract per chunk, dedupe candidates before merge).
- Vector/semantic search alongside grep; memory compaction ("decay" of stale facts into an archive).
- Auth, rate limiting, structured JSON logs, metrics (queue depth, job latency, LLM token spend).
- CI-managed ephemeral Postgres/MinIO (testcontainers) instead of sharing the compose instances.
