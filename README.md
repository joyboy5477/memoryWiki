# Memory Wiki

Ingests conversation transcripts, extracts durable "memories" with an LLM, stores them as a file tree in S3-compatible object storage, and exposes unix-style `ls` / `cat` / `grep` REST endpoints over that tree.

## Quick start

```bash
docker compose up --build
```

No `.env` needed: without an API key the worker uses a deterministic offline stub, so the pipeline works out of the box. For real LLM extraction:

```bash
cp .env.example .env    # add your OPENAI_API_KEY
docker compose up --build
```

Try it (second terminal):

```bash
python scripts/seed.py   # posts sample transcripts, prints ls/grep/cat output
```

- API docs: http://localhost:8000/docs
- MinIO console: http://localhost:9001 (minioadmin / minioadmin)
- Port taken? Override in `.env`: `API_PORT`, `POSTGRES_PORT`, `MINIO_PORT`

## API

| Method | Path | What it does |
|---|---|---|
| `POST` | `/transcripts` | Ingest `{"messages": [...]}` or `{"text": "..."}`. Returns 201 + id. Identical content again → 200, same id, no duplicate job. |
| `GET` | `/transcripts/:id` | The stored transcript + `memory_status` (pending → processing → done / failed). |
| `GET` | `/memories/ls?path=&recursive=` | List a directory of the memory tree. |
| `GET` | `/memories/cat?path=` | Read one memory file. |
| `GET` | `/memories/grep?pattern=&path=&ignore_case=` | Regex search; returns file, line number, line. |

Every error uses one envelope — `{"error": {"code", "message"}}` — including validation errors. Paths are checked against traversal; grep validates the regex and skips YAML frontmatter.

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

Four containers (api, worker, postgres, minio), one codebase, two entrypoints.

**Background processing** — Postgres is the queue. Semantics: atomic enqueue (job inserted in the same transaction as the transcript), at-least-once processing, idempotent worker.

- Claim via `SELECT … FOR UPDATE SKIP LOCKED`
- Retry with exponential backoff (5s / 25s / 125s), then dead-letter with the error stored
- Stale jobs (worker died mid-job) are reclaimed after 10 min; if that was the final attempt, dead-lettered
- Retries can't duplicate output: the pipeline strips its own prior facts before re-merging

Why not Redis/Celery? Transactional enqueue and one less service. The queue is isolated in `app/services/queue.py`, so swapping to SQS at scale is a local change.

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

One page per entity, updated over time — a wiki, not a log dump. The taxonomy is small on purpose: every extra category is another way for the LLM to misfile a fact, and these four buckets fit conversations from any domain.

Each file is markdown with YAML frontmatter:

```markdown
# Sarah Chen — Profile
> Summary: Payments engineer at Stripe in Seattle.

- Sarah Chen works at Stripe as a payments engineer (source: abc-123)
- Sarah Chen lives in Seattle (source: abc-123, def-456)
```

**The design thesis: retrieval quality is decided at write time.** Grep is a dumb string matcher, so every writing rule exists to make its results useful:

- One self-contained fact per line → a match is a complete answer
- Literal names, no pronouns → obvious search terms hit
- `(source: id)` on every line → every fact traceable to its conversation
- `> Summary:` per file → `grep Summary:` is a table of contents
- Relationship verbs kept in the line → `grep "works at"` lists every employment relation

**Pipeline: extract → route → merge (two LLM calls + deterministic routing).**

1. **Extract** — whole transcript + the current file listing → facts grouped by target path (structured outputs, so parsing can't break). Seeing the existing tree keeps entities consistent: "Sarah from payments" files into the existing `people/sarah-chen/`. Empty result is valid. Paths are re-validated in code, never trusted.
2. **Route** — deterministic code, between the LLM calls: a fact mentioning a person who already has a file is *also* merged into their profile ("Priya deployed X" updates `people/priya/` even when filed under the topic). Plain text matching suffices because the writing rules force literal names into every line — no embeddings needed.
3. **Merge** — per file: existing body + new facts → updated body. Duplicates get the new source id appended; contradictions and resolved plans are superseded with a dated note (history survives); implied facts get `(unconfirmed)`.

**Append, merge, or update? Merge-with-supersede** — blind append duplicates, blind update loses history. Costs one extra LLM call per touched file.

**Model choice matters (measured, not assumed):** in live runs, `gpt-4o-mini` sometimes appends an outcome next to the plan it resolves instead of superseding it, even with a worked example in the prompt; `gpt-4o` applies the supersede rule reliably. `OPENAI_MODEL` selects the model — default is the cheap one, set `gpt-4o` for visibly better merge quality.

Prompts are versioned code in `app/prompts/`.

## Testing

```bash
make unit           # 50 tests, no services (~0.5s)
make services       # start postgres + minio
make integration    # 14 tests: real Postgres + MinIO, LLM mocked
make up && make e2e # 1 test: POST → worker → grep finds the fact
```

- **Unit**: path traversal, frontmatter round-trip, idempotent re-processing, pipeline logic (LLM mocked, in-memory store), router error codes
- **Integration**: dedupe, retry → backoff → dead-letter, stale-job reclaim, merges landing in a real bucket; auto-skips if services are down
- **E2E**: full stack over HTTP using the deterministic stub

## How it scales

Principle: the file tree is the source of truth; everything else is a derived, rebuildable index. Nothing below changes the API or file format.

| Breaks at scale | Fix |
|---|---|
| Entity slug drift ("sarah" vs "sarah-chen") | Tree-aware extraction (done); alias registry + entity-resolution step next |
| Hot files grow forever (`tasks/commitments.md`) | Shard by entity, archive stale items, split large files |
| Concurrent merges lose updates | Per-path advisory lock (single worker today, so writes are serialized) |
| Grep reads every byte (capped at 500 files) | Full-text index behind the same endpoint; embeddings later |
| `transcripts/` becomes a huge flat dir | Shard by date |
| LLM cost grows linearly | Skip empty merges (done), batch, cheaper merge model |

## Assumptions

- Single tenant, no auth
- Transcripts ≤ 80k chars (~20k tokens — fits the model context; longer needs chunking)
- One worker process; scale-out needs the per-path lock above
- LLM output is validated (taxonomy, path safety) before anything is written

## Tradeoffs considered

| Chose | Over | Because |
|---|---|---|
| Postgres as queue | Redis/Celery | Transactional enqueue, one less service |
| Two-phase extract→merge | Single-shot | Precise merges, idempotent retries |
| Markdown + frontmatter | JSON files | cat is readable, grep lines are meaningful |
| Stable semantic paths | Per-transcript files | Knowledge consolidates instead of piling up |
| Streaming grep | Search index | Correct and simple at this scale |
| `create_all` | Alembic | Two tables, greenfield; Alembic when schema evolves |

## With more time

1. **Prompt eval harness** — golden transcripts with scored assertions; comes first, since prompt changes are unmeasurable without it
2. **Deterministic routing + entity registry** — extraction returns structured memories (subject, type, aliases); code picks the path via a canonical-entity registry in Postgres. Kills slug drift entirely; deferred because it changes the extraction contract and needs evals in place
3. **Merge safety guard** — verify no previously-cited fact disappears without an explicit supersede; retry otherwise
4. Richer taxonomy when data earns it (`projects/`, `organizations/`, archive lifecycle)
5. Per-path locks (multiple workers), long-transcript chunking, semantic search alongside grep, compaction of stale facts
6. Auth, rate limiting, metrics (queue depth, job latency, token spend), Alembic, testcontainers-based CI
