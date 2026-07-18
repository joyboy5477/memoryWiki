"""End-to-end: full docker compose stack (API + worker + Postgres + MinIO).

    docker compose up -d --build
    pytest tests/e2e

Designed for the default offline stub (OPENAI_API_KEY=fake), which
deterministically turns substantive user messages into memory facts.
Auto-skips if the API isn't reachable.
"""
import os
import time
import uuid

import httpx
import pytest

BASE = os.environ.get("E2E_BASE_URL", "http://localhost:8000")

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def api() -> httpx.Client:
    client = httpx.Client(base_url=BASE, timeout=30)
    try:
        client.get("/healthz").raise_for_status()
    except Exception:
        pytest.skip(f"API not reachable at {BASE} — run: docker compose up -d --build")
    return client


def test_transcript_to_greppable_memory(api):
    token = f"codename-{uuid.uuid4().hex[:12]}"
    payload = {
        "messages": [
            {"role": "user", "content": f"My side project {token} is a budgeting CLI written in Rust."},
            {"role": "assistant", "content": "Sounds like a fun project!"},
        ],
        "metadata": {"suite": "e2e"},
    }

    created = api.post("/transcripts", json=payload)
    assert created.status_code == 201
    tid = created.json()["id"]

    # duplicate ingest → dedupe
    dup = api.post("/transcripts", json=payload)
    assert dup.status_code == 200
    assert dup.json()["id"] == tid

    # wait for the worker
    deadline = time.monotonic() + 90
    status = "pending"
    while time.monotonic() < deadline:
        status = api.get(f"/transcripts/{tid}").json()["memory_status"]
        if status in ("done", "failed"):
            break
        time.sleep(1.0)
    assert status == "done", f"worker did not finish (status={status})"

    # the unique token must now be greppable in the memory tree
    hits = api.get("/memories/grep", params={"pattern": token}).json()
    assert hits["match_count"] >= 1
    memory_file = hits["matches"][0]["file"]

    # the matched line is a self-contained cited fact
    assert tid in hits["matches"][0]["line"]

    # cat the file grep pointed at
    content = api.get("/memories/cat", params={"path": memory_file}).json()["content"]
    assert token in content

    # provenance file exists and points at the touched file
    prov = api.get("/memories/cat", params={"path": f"transcripts/{tid}.md"})
    assert prov.status_code == 200
    assert memory_file in prov.json()["content"]

    # tree is navigable from the root
    root = api.get("/memories/ls").json()["entries"]
    assert any(e["type"] == "directory" for e in root)
