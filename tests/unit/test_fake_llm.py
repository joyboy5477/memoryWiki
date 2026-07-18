"""The offline stub must behave like a well-behaved LLM: skip small talk, cite sources."""
from app.services.llm import _fake_extract, _fake_merge


def test_small_talk_yields_nothing():
    content = {"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello!"}]}
    assert _fake_extract(content) == []


def test_substantive_user_messages_become_facts():
    content = {
        "messages": [
            {"role": "user", "content": "I'm Sarah Chen and I just started as a payments engineer at Stripe."},
            {"role": "assistant", "content": "This assistant line must be ignored even though it is long enough."},
        ]
    }
    memories = _fake_extract(content)
    assert len(memories) == 1
    assert memories[0]["path"] == "people/user/profile.md"
    assert memories[0]["facts"] == ["I'm Sarah Chen and I just started as a payments engineer at Stripe."]


def test_fake_merge_appends_with_citation_and_adds_header():
    body = _fake_merge("topics/rust-cli.md", "t-9", ["Building a CLI in Rust"], "")
    assert body.startswith("# Rust Cli")
    assert "> Summary:" in body
    assert "- Building a CLI in Rust (source: t-9)" in body

    # merging into an existing body preserves it
    body2 = _fake_merge("topics/rust-cli.md", "t-10", ["Chose clap for args"], body)
    assert "Building a CLI in Rust" in body2
    assert "- Chose clap for args (source: t-10)" in body2
    assert body2.count("# Rust Cli") == 1
