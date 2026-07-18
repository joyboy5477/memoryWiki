#!/usr/bin/env python3
"""Demo/seed script: POSTs sample transcripts, waits for processing, shows the tree.

Usage (API must be running, e.g. via `docker compose up`):

    python scripts/seed.py [--base-url http://localhost:8000]

Works offline with the fake LLM (OPENAI_API_KEY=fake in .env).
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

FIXTURES = [
    {
        "messages": [
            {"role": "user", "content": "Hey, I'm Sarah Chen. I just moved to Seattle for a new job at Stripe as a payments engineer."},
            {"role": "assistant", "content": "Congrats on the move and the new role! How are you finding Seattle?"},
            {"role": "user", "content": "Loving it so far. I'm also learning Rust on the side — I want to use it for a side project, a CLI budgeting tool."},
        ],
        "metadata": {"source": "seed-fixture-1"},
    },
    {
        "messages": [
            {"role": "user", "content": "Quick update: I decided to build the budgeting CLI in Rust with clap for argument parsing, over Go. Rust's type system won me over."},
            {"role": "assistant", "content": "Solid choice. clap is the standard for Rust CLIs."},
            {"role": "user", "content": "Also, reminder that I promised to send Priya the design doc by Friday."},
        ],
        "metadata": {"source": "seed-fixture-2"},
    },
    {
        "messages": [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "Hello! How can I help you today?"},
            {"role": "user", "content": "nothing really, just saying hi"},
        ],
        "metadata": {"source": "seed-fixture-3-small-talk"},
    },
]


def request(method: str, url: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        print(f"  ! {method} {url} -> {e.code}: {e.read().decode()[:200]}", file=sys.stderr)
        raise


def wait_for_status(base: str, tid: str, timeout_s: float = 120.0) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        status = request("GET", f"{base}/transcripts/{tid}")["memory_status"]
        if status in ("done", "failed"):
            return status
        time.sleep(1.5)
    return "timeout"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    print(f"Seeding {len(FIXTURES)} transcripts against {base} ...\n")
    ids = []
    for i, fixture in enumerate(FIXTURES, 1):
        out = request("POST", f"{base}/transcripts", fixture)
        ids.append(out["id"])
        print(f"  [{i}] POST /transcripts -> id={out['id']} status={out['memory_status']}")

    print("\nWaiting for the worker to process them ...")
    for tid in ids:
        status = wait_for_status(base, tid)
        print(f"  {tid}: {status}")

    print("\n$ ls /")
    tree = request("GET", f"{base}/memories/ls?recursive=true")
    for entry in tree["entries"]:
        print(f"  {entry['name']}  ({entry['size']} bytes)")

    print("\n$ grep -ri 'rust' /")
    hits = request("GET", f"{base}/memories/grep?pattern=rust")
    for m in hits["matches"]:
        print(f"  {m['file']}:{m['line_number']}: {m['line']}")

    if tree["entries"]:
        first = tree["entries"][0]["name"]
        print(f"\n$ cat {first}")
        print(request("GET", f"{base}/memories/cat?path={first}")["content"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
