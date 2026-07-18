import pytest

from app.services import paths


def test_root_is_empty_string():
    assert paths.normalize("") == ""
    assert paths.normalize("/") == ""
    assert paths.normalize("   ") == ""


def test_strips_slashes_and_normalizes():
    assert paths.normalize("/people/joyboy/") == "people/joyboy"
    assert paths.normalize("people//joyboy") == "people/joyboy"
    assert paths.normalize("people/./joyboy") == "people/joyboy"


@pytest.mark.parametrize(
    "bad",
    [
        "../etc/passwd",
        "people/../../secrets",
        "a/../..",
        "..",
        "people\\joyboy",
        "people/\x00evil",
        ".hidden/file.md",       # segments must start alphanumeric
        "people/|pipe.md",       # illegal character
    ],
)
def test_rejects_traversal_and_illegal_segments(bad):
    with pytest.raises(paths.InvalidPath):
        paths.normalize(bad)


def test_interior_dotdot_that_normalizes_safely_is_allowed():
    # normpath collapses this inside the tree — no escape, so it's fine
    assert paths.normalize("people/x/../joyboy/profile.md") == "people/joyboy/profile.md"


def test_allows_spaces_dots_hyphens_inside_segments():
    assert paths.normalize("topics/apartment-search.md") == "topics/apartment-search.md"
    assert paths.normalize("decisions/2026-07 tech stack.md") == "decisions/2026-07 tech stack.md"
