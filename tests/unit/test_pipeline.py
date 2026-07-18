"""Pipeline unit tests: LLM calls mocked, storage in memory."""
from app.services import llm, memory_files, pipeline


def _stub_merge(path, transcript_id, facts, existing_body):
    """Deterministic merge: append facts as cited bullets (mimics the prompt contract)."""
    header = existing_body if existing_body else "# Title\n> Summary: stub."
    bullets = "\n".join(f"- {f} (source: {transcript_id})" for f in facts)
    return f"{header}\n{bullets}"


def test_writes_memory_and_provenance(fake_store, monkeypatch):
    monkeypatch.setattr(
        llm, "extract_memories",
        lambda tid, content: [{"path": "people/sarah/profile.md", "facts": ["Sarah lives in Seattle"], "confidence": "high"}],
    )
    monkeypatch.setattr(llm, "merge_file", _stub_merge)

    touched = pipeline.process_transcript("t-1", {"messages": []}, store=fake_store)

    assert touched == ["people/sarah/profile.md"]
    meta, body = memory_files.parse(fake_store.files["people/sarah/profile.md"])
    assert meta["source_transcripts"] == ["t-1"]
    assert "- Sarah lives in Seattle (source: t-1)" in body
    assert "transcripts/t-1.md" in fake_store.files


def test_invalid_candidates_are_dropped(fake_store, monkeypatch):
    monkeypatch.setattr(
        llm, "extract_memories",
        lambda tid, content: [
            {"path": "../../etc/passwd", "facts": ["evil"], "confidence": "high"},
            {"path": "secrets/creds.md", "facts": ["outside taxonomy"], "confidence": "high"},
            {"path": "people/ok/profile.md", "facts": ["fine"], "confidence": "high"},
            {"path": "people/ok/notes.txt", "facts": ["not markdown"], "confidence": "high"},
        ],
    )
    monkeypatch.setattr(llm, "merge_file", _stub_merge)

    touched = pipeline.process_transcript("t-2", {"messages": []}, store=fake_store)

    assert touched == ["people/ok/profile.md"]
    assert "secrets/creds.md" not in fake_store.files


def test_retry_is_idempotent(fake_store, monkeypatch):
    """Processing the same transcript twice must not duplicate its facts."""
    monkeypatch.setattr(
        llm, "extract_memories",
        lambda tid, content: [{"path": "topics/rust.md", "facts": ["User is learning Rust"], "confidence": "high"}],
    )
    monkeypatch.setattr(llm, "merge_file", _stub_merge)

    pipeline.process_transcript("t-3", {"messages": []}, store=fake_store)
    _, body_first = memory_files.parse(fake_store.files["topics/rust.md"])
    pipeline.process_transcript("t-3", {"messages": []}, store=fake_store)  # simulated retry
    meta, body_second = memory_files.parse(fake_store.files["topics/rust.md"])

    assert body_second == body_first
    assert body_second.count("User is learning Rust") == 1
    assert meta["source_transcripts"] == ["t-3"]  # not [t-3, t-3]


def test_empty_extraction_writes_only_provenance(fake_store, monkeypatch):
    monkeypatch.setattr(llm, "extract_memories", lambda tid, content: [])

    touched = pipeline.process_transcript("t-4", {"messages": []}, store=fake_store)

    assert touched == []
    assert list(fake_store.files) == ["transcripts/t-4.md"]
    assert "No durable memories" in fake_store.files["transcripts/t-4.md"]


def test_candidates_with_blank_facts_skipped(fake_store, monkeypatch):
    monkeypatch.setattr(
        llm, "extract_memories",
        lambda tid, content: [{"path": "topics/x.md", "facts": ["  ", ""], "confidence": "medium"}],
    )
    touched = pipeline.process_transcript("t-5", {"messages": []}, store=fake_store)
    assert touched == []
    assert "topics/x.md" not in fake_store.files
