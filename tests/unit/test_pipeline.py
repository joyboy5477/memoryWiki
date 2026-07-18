"""Pipeline unit tests: LLM calls mocked, storage in memory."""
from app.services import llm, memory_files, pipeline


def _stub_merge(path, transcript_id, facts, existing_body, **kwargs):
    """Deterministic merge: append facts as cited bullets (mimics the prompt contract)."""
    header = existing_body if existing_body else "# Title\n> Summary: stub."
    bullets = "\n".join(f"- {f} (source: {transcript_id})" for f in facts)
    return f"{header}\n{bullets}"


def _extract_returning(candidates):
    return lambda tid, content, existing_paths=None: candidates


def test_writes_memory_and_provenance(fake_store, monkeypatch):
    monkeypatch.setattr(
        llm, "extract_memories",
        _extract_returning([{"path": "people/sarah/profile.md", "facts": ["Sarah lives in Seattle"], "confidence": "high"}]),
    )
    monkeypatch.setattr(llm, "merge_file", _stub_merge)

    touched = pipeline.process_transcript("t-1", {"messages": []}, store=fake_store)

    assert touched == ["people/sarah/profile.md"]
    meta, body = memory_files.parse(fake_store.files["people/sarah/profile.md"])
    assert meta["source_transcripts"] == ["t-1"]
    assert "- Sarah lives in Seattle (source: t-1)" in body
    assert "transcripts/t-1.md" in fake_store.files


def test_extractor_sees_existing_tree(fake_store, monkeypatch):
    """Entity consistency: the current tree must be passed into extraction."""
    fake_store.write("people/sarah-chen/profile.md", memory_files.compose("people/sarah-chen/profile.md", "# S", []))
    fake_store.write("transcripts/old.md", memory_files.compose("transcripts/old.md", "# T", []))
    seen = {}

    def spy_extract(tid, content, existing_paths=None):
        seen["paths"] = existing_paths
        return []

    monkeypatch.setattr(llm, "extract_memories", spy_extract)
    pipeline.process_transcript("t-2", {"messages": []}, store=fake_store)

    assert "people/sarah-chen/profile.md" in seen["paths"]
    assert "transcripts/old.md" not in seen["paths"]  # provenance is not an entity


def test_merge_receives_siblings_and_confidence(fake_store, monkeypatch):
    monkeypatch.setattr(
        llm, "extract_memories",
        _extract_returning([
            {"path": "people/sarah/profile.md", "facts": ["works at Stripe"], "confidence": "high"},
            {"path": "topics/rust-cli.md", "facts": ["maybe using clap"], "confidence": "medium"},
        ]),
    )
    calls = []

    def spy_merge(path, tid, facts, body, siblings=None, unconfirmed=False):
        calls.append({"path": path, "siblings": siblings, "unconfirmed": unconfirmed})
        return "# X\n> Summary: s.\n- f (source: t)"

    monkeypatch.setattr(llm, "merge_file", spy_merge)
    pipeline.process_transcript("t-3", {"messages": []}, store=fake_store)

    assert calls[0]["siblings"] == ["topics/rust-cli.md"]  # each file learns about the other
    assert calls[1]["siblings"] == ["people/sarah/profile.md"]
    assert calls[0]["unconfirmed"] is False
    assert calls[1]["unconfirmed"] is True  # medium confidence flows through


def test_index_is_rebuilt_with_summaries(fake_store, monkeypatch):
    monkeypatch.setattr(
        llm, "extract_memories",
        _extract_returning([{"path": "topics/rust.md", "facts": ["learning Rust"], "confidence": "high"}]),
    )
    monkeypatch.setattr(
        llm, "merge_file",
        lambda *a, **kw: "# Rust\n> Summary: Rust learning journey.\n- learning Rust (source: t-4)",
    )

    pipeline.process_transcript("t-4", {"messages": []}, store=fake_store)

    _, index_body = memory_files.parse(fake_store.files["index.md"])
    assert "- topics/rust.md — Rust learning journey." in index_body
    assert "transcripts/" not in index_body  # provenance stays out of the index


def test_fact_mentioning_known_person_also_routes_to_their_profile(fake_store, monkeypatch):
    """'Priya deployed X' filed under a topic must ALSO merge into people/priya/,
    so her stale facts get superseded even when the extractor chose the topic file."""
    fake_store.write("people/priya/profile.md", memory_files.compose(
        "people/priya/profile.md", "# Priya\n> Summary: staging.\n- Priya plans to stay in staging (source: t-old)", ["t-old"]
    ))
    monkeypatch.setattr(
        llm, "extract_memories",
        _extract_returning([{"path": "topics/notifications.md",
                             "facts": ["Priya deployed the notification service to production"],
                             "confidence": "high"}]),
    )
    monkeypatch.setattr(llm, "merge_file", _stub_merge)

    touched = pipeline.process_transcript("t-10", {"messages": []}, store=fake_store)

    assert set(touched) == {"topics/notifications.md", "people/priya/profile.md"}
    _, body = memory_files.parse(fake_store.files["people/priya/profile.md"])
    assert "deployed the notification service" in body


def test_routing_is_conservative(fake_store, monkeypatch):
    """No name match -> no routing; 'user' slug and partial multi-word names never match."""
    fake_store.write("people/user/profile.md", memory_files.compose("people/user/profile.md", "# U", []))
    fake_store.write("people/sarah-chen/profile.md", memory_files.compose("people/sarah-chen/profile.md", "# S", []))
    monkeypatch.setattr(
        llm, "extract_memories",
        _extract_returning([{"path": "topics/infra.md",
                             "facts": ["The user asked Sarah about the migration plan"],
                             "confidence": "high"}]),
    )
    monkeypatch.setattr(llm, "merge_file", _stub_merge)

    touched = pipeline.process_transcript("t-11", {"messages": []}, store=fake_store)

    # "Sarah" alone must not match slug "sarah-chen" (needs "Chen" too),
    # and the literal word "user" must never route to people/user/.
    assert touched == ["topics/infra.md"]


def test_duplicate_path_candidates_are_grouped_not_lost(fake_store, monkeypatch):
    """Two candidates targeting the same file must yield ONE merge with all facts.

    Regression: per-candidate merging let the second merge's idempotency
    stripping delete the first candidate's just-written facts.
    """
    monkeypatch.setattr(
        llm, "extract_memories",
        _extract_returning([
            {"path": "people/sarah/profile.md", "facts": ["works at Stripe"], "confidence": "high"},
            {"path": "people/sarah/profile.md", "facts": ["lives in Seattle", "works at Stripe"], "confidence": "medium"},
        ]),
    )
    merge_calls = []

    def counting_merge(path, tid, facts, body, **kwargs):
        merge_calls.append(facts)
        return _stub_merge(path, tid, facts, body)

    monkeypatch.setattr(llm, "merge_file", counting_merge)
    touched = pipeline.process_transcript("t-9", {"messages": []}, store=fake_store)

    assert touched == ["people/sarah/profile.md"]
    assert len(merge_calls) == 1  # one merge per file, not per candidate
    assert merge_calls[0] == ["works at Stripe", "lives in Seattle"]  # deduped, order kept
    _, body = memory_files.parse(fake_store.files["people/sarah/profile.md"])
    assert "works at Stripe" in body and "lives in Seattle" in body


def test_invalid_candidates_are_dropped(fake_store, monkeypatch):
    monkeypatch.setattr(
        llm, "extract_memories",
        _extract_returning([
            {"path": "../../etc/passwd", "facts": ["evil"], "confidence": "high"},
            {"path": "secrets/creds.md", "facts": ["outside taxonomy"], "confidence": "high"},
            {"path": "people/ok/profile.md", "facts": ["fine"], "confidence": "high"},
            {"path": "people/ok/notes.txt", "facts": ["not markdown"], "confidence": "high"},
        ]),
    )
    monkeypatch.setattr(llm, "merge_file", _stub_merge)

    touched = pipeline.process_transcript("t-5", {"messages": []}, store=fake_store)

    assert touched == ["people/ok/profile.md"]
    assert "secrets/creds.md" not in fake_store.files


def test_retry_is_idempotent(fake_store, monkeypatch):
    """Processing the same transcript twice must not duplicate its facts."""
    monkeypatch.setattr(
        llm, "extract_memories",
        _extract_returning([{"path": "topics/rust.md", "facts": ["User is learning Rust"], "confidence": "high"}]),
    )
    monkeypatch.setattr(llm, "merge_file", _stub_merge)

    pipeline.process_transcript("t-6", {"messages": []}, store=fake_store)
    _, body_first = memory_files.parse(fake_store.files["topics/rust.md"])
    pipeline.process_transcript("t-6", {"messages": []}, store=fake_store)  # simulated retry
    meta, body_second = memory_files.parse(fake_store.files["topics/rust.md"])

    assert body_second == body_first
    assert body_second.count("User is learning Rust") == 1
    assert meta["source_transcripts"] == ["t-6"]  # not [t-6, t-6]


def test_empty_extraction_writes_only_provenance_and_index(fake_store, monkeypatch):
    monkeypatch.setattr(llm, "extract_memories", _extract_returning([]))

    touched = pipeline.process_transcript("t-7", {"messages": []}, store=fake_store)

    assert touched == []
    assert set(fake_store.files) == {"transcripts/t-7.md", "index.md"}
    assert "No durable memories" in fake_store.files["transcripts/t-7.md"]


def test_candidates_with_blank_facts_skipped(fake_store, monkeypatch):
    monkeypatch.setattr(
        llm, "extract_memories",
        _extract_returning([{"path": "topics/x.md", "facts": ["  ", ""], "confidence": "medium"}]),
    )
    touched = pipeline.process_transcript("t-8", {"messages": []}, store=fake_store)
    assert touched == []
    assert "topics/x.md" not in fake_store.files
