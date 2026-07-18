from app.services import memory_files

BODY = """# Joyboy — Profile
> Summary: USC student.

- Joyboy studies at USC (source: aaa)
- Joyboy prefers Python (source: aaa, bbb)
- A line with no citation at all
- Joyboy is learning Rust (source: bbb)"""


def test_compose_parse_roundtrip():
    raw = memory_files.compose("people/joyboy/profile.md", BODY, ["bbb", "aaa", "aaa"])
    meta, body = memory_files.parse(raw)
    assert meta["path"] == "people/joyboy/profile.md"
    assert meta["source_transcripts"] == ["aaa", "bbb"]  # deduped + sorted
    assert "updated_at" in meta
    assert body.strip() == BODY.strip()


def test_strip_drops_lines_solely_from_transcript():
    out = memory_files.strip_transcript_facts(BODY, "aaa")
    assert "studies at USC" not in out  # aaa was its only source
    assert "prefers Python" in out      # multi-source line survives...
    assert "(source: bbb)" in out       # ...with aaa removed from the citation
    assert "aaa" not in out


def test_strip_keeps_uncited_lines_and_other_sources():
    out = memory_files.strip_transcript_facts(BODY, "aaa")
    assert "A line with no citation at all" in out
    assert "learning Rust" in out


def test_strip_is_noop_for_unknown_transcript():
    assert memory_files.strip_transcript_facts(BODY, "zzz") == BODY
