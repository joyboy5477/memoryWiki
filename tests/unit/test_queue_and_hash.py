from app.routers.transcripts import content_hash
from app.services.queue import backoff_seconds


def test_content_hash_is_order_independent():
    a = {"messages": [{"role": "user", "content": "hi"}], "metadata": {"x": 1, "y": 2}}
    b = {"metadata": {"y": 2, "x": 1}, "messages": [{"role": "user", "content": "hi"}]}
    assert content_hash(a) == content_hash(b)


def test_content_hash_differs_on_content():
    a = {"messages": [{"role": "user", "content": "hi"}], "metadata": {}}
    b = {"messages": [{"role": "user", "content": "hi!"}], "metadata": {}}
    assert content_hash(a) != content_hash(b)


def test_backoff_is_exponential():
    assert [backoff_seconds(n) for n in (1, 2, 3)] == [5, 25, 125]
