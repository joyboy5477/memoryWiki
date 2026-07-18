"""Router-level tests for ls/cat/grep with the store faked — no DB, no MinIO.

(TestClient is used without a `with` block on purpose: that skips the lifespan
hook, so no database connection is attempted.)
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import memory_files
from app.services.storage import get_store

client = TestClient(app)


@pytest.fixture(autouse=True)
def seeded(fake_store):
    fake_store.write(
        "people/joyboy/profile.md",
        memory_files.compose(
            "people/joyboy/profile.md",
            "# Joyboy\n> Summary: USC student.\n\n- Joyboy studies at USC (source: t1)",
            ["t1"],
        ),
    )
    fake_store.write("topics/rust.md", memory_files.compose("topics/rust.md", "# Rust\n- learning Rust (source: t1)", ["t1"]))
    app.dependency_overrides[get_store] = lambda: fake_store
    yield fake_store
    app.dependency_overrides.clear()


def test_ls_root_shows_directories():
    entries = client.get("/memories/ls").json()["entries"]
    assert {"name": "people", "type": "directory"} in entries
    assert {"name": "topics", "type": "directory"} in entries


def test_ls_directory_lists_files():
    body = client.get("/memories/ls", params={"path": "people/joyboy"}).json()
    assert [e["name"] for e in body["entries"]] == ["profile.md"]
    assert body["entries"][0]["type"] == "file"


def test_ls_recursive_flattens_tree():
    names = [e["name"] for e in client.get("/memories/ls", params={"recursive": True}).json()["entries"]]
    assert "people/joyboy/profile.md" in names
    assert "topics/rust.md" in names


def test_ls_missing_directory_404():
    resp = client.get("/memories/ls", params={"path": "nope"})
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


def test_cat_returns_content():
    resp = client.get("/memories/cat", params={"path": "people/joyboy/profile.md"})
    assert resp.status_code == 200
    assert "Joyboy studies at USC" in resp.json()["content"]


def test_cat_on_directory_400():
    resp = client.get("/memories/cat", params={"path": "people"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "is_directory"


def test_cat_missing_file_404():
    assert client.get("/memories/cat", params={"path": "people/ghost.md"}).status_code == 404


def test_grep_finds_facts_with_line_numbers():
    body = client.get("/memories/grep", params={"pattern": "USC"}).json()
    # matches both the "> Summary:" line and the fact bullet
    assert body["match_count"] == 2
    assert {m["file"] for m in body["matches"]} == {"people/joyboy/profile.md"}
    assert all("USC" in m["line"] for m in body["matches"])
    assert all(m["line_number"] > 0 for m in body["matches"])


def test_grep_skips_yaml_frontmatter():
    # every frontmatter block contains "path:" — must produce zero matches
    assert client.get("/memories/grep", params={"pattern": "^path:"}).json()["match_count"] == 0
    # "updated_at" only appears in frontmatter too
    assert client.get("/memories/grep", params={"pattern": "updated_at"}).json()["match_count"] == 0


def test_grep_case_sensitivity_flag():
    assert client.get("/memories/grep", params={"pattern": "usc"}).json()["match_count"] == 2
    assert client.get("/memories/grep", params={"pattern": "usc", "ignore_case": False}).json()["match_count"] == 0


def test_grep_invalid_regex_400():
    resp = client.get("/memories/grep", params={"pattern": "["})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_regex"


@pytest.mark.parametrize("endpoint", ["/memories/ls", "/memories/cat", "/memories/grep"])
def test_path_traversal_rejected_everywhere(endpoint):
    params = {"path": "../../etc"}
    if endpoint.endswith("grep"):
        params["pattern"] = "x"
    resp = client.get(endpoint, params=params)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_path"


def test_validation_errors_use_the_error_envelope():
    """FastAPI validation failures must not leak the default {'detail': ...} shape."""
    resp = client.get("/memories/grep")  # missing required ?pattern=
    assert resp.status_code == 422
    body = resp.json()
    assert body["error"]["code"] == "validation_error"
    assert "pattern" in body["error"]["message"]
    assert "detail" not in body

    resp = client.post("/transcripts", json={"messages": [{"role": "robot", "content": "beep"}]})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"
