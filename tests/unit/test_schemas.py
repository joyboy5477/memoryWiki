import pytest

from app.schemas import TranscriptIn


def test_messages_pass_through():
    t = TranscriptIn(messages=[{"role": "user", "content": "hello"}], metadata={"k": "v"})
    out = t.normalized()
    assert out["messages"] == [{"role": "user", "content": "hello"}]
    assert out["metadata"] == {"k": "v"}


def test_plain_text_is_wrapped_as_user_message():
    out = TranscriptIn(text="just some text").normalized()
    assert out["messages"] == [{"role": "user", "content": "just some text"}]


def test_empty_input_rejected():
    with pytest.raises(ValueError):
        TranscriptIn().normalized()
    with pytest.raises(ValueError):
        TranscriptIn(text="   ").normalized()


def test_invalid_role_rejected():
    with pytest.raises(ValueError):
        TranscriptIn(messages=[{"role": "robot", "content": "beep"}])
