"""ls/cat/grep against real MinIO, and the pipeline writing to real MinIO (LLM mocked)."""
import pytest

from app.services import llm, memory_files, pipeline

pytestmark = pytest.mark.integration


@pytest.fixture
def seeded_tree(test_store):
    test_store.write(
        "people/sarah-chen/profile.md",
        memory_files.compose(
            "people/sarah-chen/profile.md",
            "# Sarah Chen\n> Summary: Payments engineer at Stripe in Seattle.\n\n"
            "- Sarah Chen works at Stripe as a payments engineer (source: t1)\n"
            "- Sarah Chen lives in Seattle (source: t1)",
            ["t1"],
        ),
    )
    test_store.write(
        "topics/rust-cli.md",
        memory_files.compose(
            "topics/rust-cli.md",
            "# Rust CLI project\n> Summary: Sarah's budgeting CLI in Rust.\n\n"
            "- Sarah Chen is building a budgeting CLI in Rust (source: t2)",
            ["t2"],
        ),
    )
    return test_store


def test_ls_cat_grep_over_real_bucket(client, seeded_tree):
    root = client.get("/memories/ls").json()
    assert {"name": "people", "type": "directory"} in root["entries"]

    listing = client.get("/memories/ls", params={"path": "people/sarah-chen"}).json()
    assert listing["entries"][0]["name"] == "profile.md"
    assert listing["entries"][0]["size"] > 0

    content = client.get("/memories/cat", params={"path": "topics/rust-cli.md"}).json()["content"]
    assert "budgeting CLI in Rust" in content

    hits = client.get("/memories/grep", params={"pattern": "stripe"}).json()
    assert hits["match_count"] >= 1
    assert all("Stripe" in m["line"] for m in hits["matches"])

    scoped = client.get("/memories/grep", params={"pattern": "Sarah", "path": "topics"}).json()
    assert {m["file"] for m in scoped["matches"]} == {"topics/rust-cli.md"}


def test_pipeline_merges_across_transcripts_in_minio(test_store, monkeypatch):
    """Two transcripts touching the same file: facts accumulate, sources tracked."""
    def extract_one(fact, path="people/sarah-chen/profile.md"):
        return lambda tid, content, existing_paths=None: [{"path": path, "facts": [fact], "confidence": "high"}]

    def stub_merge(path, transcript_id, facts, existing_body, **kwargs):
        base = existing_body or "# Sarah Chen\n> Summary: stub."
        return base + "\n" + "\n".join(f"- {f} (source: {transcript_id})" for f in facts)

    monkeypatch.setattr(llm, "merge_file", stub_merge)

    monkeypatch.setattr(llm, "extract_memories", extract_one("Sarah works at Stripe"))
    pipeline.process_transcript("tr-a", {"messages": []}, store=test_store)

    monkeypatch.setattr(llm, "extract_memories", extract_one("Sarah is learning Rust"))
    pipeline.process_transcript("tr-b", {"messages": []}, store=test_store)

    meta, body = memory_files.parse(test_store.read("people/sarah-chen/profile.md"))
    assert meta["source_transcripts"] == ["tr-a", "tr-b"]
    assert "Sarah works at Stripe (source: tr-a)" in body
    assert "Sarah is learning Rust (source: tr-b)" in body
    assert test_store.exists("transcripts/tr-a.md")
    assert test_store.exists("transcripts/tr-b.md")
