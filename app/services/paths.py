"""Memory-tree path validation and normalization.

Paths are unix-like, relative to the memory root: "people/joyboy/profile.md".
"""
import posixpath
import re

_SEGMENT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._\- ]*$")


class InvalidPath(ValueError):
    pass


def normalize(path: str) -> str:
    """Normalize a user-supplied path. Rejects traversal and odd characters.

    Returns "" for the root. Never returns a leading or trailing slash.
    """
    path = (path or "").strip().strip("/")
    if path == "":
        return ""
    if "\\" in path or "\x00" in path:
        raise InvalidPath("Path contains illegal characters.")
    normalized = posixpath.normpath(path)
    if normalized.startswith("..") or normalized.startswith("/") or "/../" in f"/{normalized}/":
        raise InvalidPath("Path traversal is not allowed.")
    for segment in normalized.split("/"):
        if not _SEGMENT_RE.match(segment):
            raise InvalidPath(f"Invalid path segment: {segment!r}")
    return normalized


def is_markdown_file(path: str) -> bool:
    return path.endswith(".md")
