# Memory Wiki

Ingests conversation transcripts, extracts durable memories with an LLM, stores them as a file tree in S3-compatible object storage, and exposes unix-style `ls` / `cat` / `grep` REST endpoints over that tree.

## How to run

**Prerequisite:** Docker Desktop, installed and running. Nothing else.

```bash
docker compose up --build
```

That single command starts everything (API, worker, Postgres, MinIO). It works with zero configuration — without an API key the worker uses a deterministic offline stub so the full pipeline is testable immediately.

For real LLM extraction:

```bash
cp .env.example .env      # put your OPENAI_API_KEY inside
docker compose up --build
```

Try it (any terminal with Python 3):

```bash
python3 scripts/seed.py   # posts sample transcripts, prints ls/grep/cat output
```

API playground: http://localhost:8000/docs · MinIO console: http://localhost:9001 (minioadmin/minioadmin). If a port is taken, override in `.env` (`API_PORT`, `POSTGRES_PORT`, `MINIO_PORT`).

## API

| Method | Path | What it does |
|---|---|---|
| POST | `/transcripts` | Ingest `{"messages": [...]}` or `{"text": "..."}` → 201 + id. Identical content again → 200, same id (idempotent). |
| GET | `/transcripts/:id` | Stored transcript + `memory_status` (pending → processing → done / failed). |
| GET | `/memories/ls?path=&recursive=` | List a directory of the memory tree. |
| GET | `/memories/cat?path=` | Read one memory file. |
| GET | `/memories/grep?pattern=&path=` | Regex search → file, line number, line. |

All errors (including validation) use one envelope: `{"error": {"code", "message"}}`. Paths are validated against traversal; grep validates the regex and skips YAML frontmatter.

## Architecture

```
 POST /transcripts → [ FastAPI ] → transcript + job inserted in ONE Postgres txn
 GET  /memories/*  → [ FastAPI ] → reads MinIO
                     [ Worker  ] → polls jobs → LLM → writes memory files to MinIO
```

**Background processing** (Postgres as the queue): atomic enqueue, at-least-once processing, idempotent worker. Claims via `FOR UPDATE SKIP LOCKED`; exponential backoff (5s/25s/125s) then dead-letter with the error stored; stale jobs from a dead worker are reclaimed (or dead-lettered if out of attempts); a retried job strips its own earlier output before re-merging, so retries never duplicate.

## Memory design

```
memories/
├── index.md                       # auto-generated table of contents
├── people/<slug>/profile.md       # who someone is
├── people/<slug>/projects.md      # what they're building
├── topics/<slug>.md               # recurring subjects
├── decisions/<yyyy-mm>-<slug>.md  # choices made, with rationale
├── tasks/commitments.md           # promises, owners, deadlines
└── transcripts/<id>.md            # provenance: what each transcript touched
```

One page per entity, updated over time — a wiki, not a log dump. The taxonomy is deliberately small: every extra category is another way for the LLM to misfile a fact, and these buckets fit conversations from any domain.

Files are markdown with YAML frontmatter, written under grep-first rules — **retrieval quality is decided at write time**:

```markdown
# Sarah Chen — Profile
> Summary: Payments engineer at Stripe in Seattle.

- Sarah Chen works at Stripe as a payments engineer (source: abc-123)
```

One self-contained fact per line (a grep match is a complete answer) · literal names, no pronouns · a source citation on every line · a `> Summary:` line per file (`grep Summary:` = table of contents).

**Pipeline — extract → route → merge:**

1. **Extract** (LLM, structured outputs): whole transcript + the current file listing → facts grouped by target path. Seeing the existing tree keeps entities consistent ("Sarah from payments" reuses `people/sarah-chen/`). An empty result is valid; paths are re-validated in code, never trusted.
2. **Route** (deterministic code): a fact mentioning a person who already has a file is also merged into their profile, so their page updates even when the fact was filed under a topic.
3. **Merge** (LLM, per file): existing body + new facts → updated body. Duplicates get the new source id appended; contradictions and resolved plans are **superseded with a dated note** (history survives); implied facts get `(unconfirmed)`.

**Append, merge, or update? Merge-with-supersede** — blind append duplicates, blind update loses history. Measured note: `gpt-4o` applies the supersede rule more reliably than the default `gpt-4o-mini`; switch via `OPENAI_MODEL`.

## Testing

```bash
make unit           # 52 tests, no services (~0.5s)
make services       # start postgres + minio
make integration    # 14 tests: real Postgres + MinIO, LLM mocked
make up && make e2e # 1 test: POST → worker → grep finds the fact
```

Unit: path traversal, frontmatter round-trip, idempotent re-processing, pipeline logic and routing (LLM mocked). Integration: dedupe, retry → dead-letter, stale-job reclaim, real bucket merges. E2E: full stack over HTTP with the deterministic stub.

## Assumptions

- Single tenant, no auth
- Transcripts ≤ 80k chars (fits model context; longer would need chunking)
- One worker process (serializes memory writes; scale-out needs a per-path lock)
- LLM output is validated (taxonomy, path safety) before anything is written

## Tradeoffs considered

| Chose | Over | Because |
|---|---|---|
| Postgres as queue | Redis/Celery | Enqueue in the same transaction as the insert; one less service |
| Two-phase extract→merge | Single-shot | Precise merges, idempotent retries |
| Markdown + frontmatter | JSON files | cat is readable, grep lines are meaningful |
| Stable semantic paths | Per-transcript files | Knowledge consolidates instead of piling up |
| Streaming grep (500-file cap) | Search index | Correct and simple at this scale |

## With more time

The main thing I want to build is a **reasoning layer between the LLM and the storage**. Today the LLM edits memory files directly; the design I'm aiming for separates *what was learned* from *deciding where it belongs*:

- **A memory graph on top of the file tree** — every memory file becomes a node, linked by the entities and topics it mentions. An incoming fact first *queries* this graph (lexical + semantic search over file summaries) to find which sections it affects — including files it contradicts — and only then are targeted merges applied. The tree stays the storage format; the graph is a derived, rebuildable index that does the routing and cross-file invalidation the current per-file merge can't.
- **Prompt eval harness** — golden transcripts with scored assertions, so extraction/merge quality is measured on every prompt or model change instead of eyeballed.
- **Merge safety guard** — verify no previously-cited fact disappears without an explicit supersede.
- Entity alias registry, per-path locks for multiple workers, long-transcript chunking, memory compaction/decay, auth and metrics.
