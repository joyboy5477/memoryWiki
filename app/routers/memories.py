"""Unix-style REST endpoints over the memory file tree: ls, cat, grep."""
import re

from fastapi import APIRouter, Depends, Query

from app import errors
from app.config import settings
from app.services import paths
from app.services.storage import MemoryStore, get_store

router = APIRouter(prefix="/memories", tags=["memories"])


def _validated(path: str) -> str:
    try:
        return paths.normalize(path)
    except paths.InvalidPath as e:
        raise errors.bad_request(str(e), code="invalid_path")


@router.get("/ls")
def ls(
    path: str = Query("", description="Directory path, e.g. 'people/'. Empty = root."),
    recursive: bool = Query(False),
    store: MemoryStore = Depends(get_store),
) -> dict:
    norm = _validated(path)
    if norm and not store.dir_exists(norm):
        # Allow `ls` of a file path to behave like unix ls <file>
        if store.exists(norm):
            _, files = store.list_dir(norm.rsplit("/", 1)[0] if "/" in norm else "")
            match = [f for f in files if f.key == norm]
            return {"path": norm, "entries": [_file_entry(match[0], base="")]} if match else {"path": norm, "entries": []}
        raise errors.not_found(f"No such directory: {norm}")

    if recursive:
        files = store.list_all(norm)
        entries = [_file_entry(f, base="") for f in files]
    else:
        dirs, files = store.list_dir(norm)
        entries = [{"name": d, "type": "directory"} for d in dirs] + [
            _file_entry(f, base=f"{norm}/" if norm else "") for f in files
        ]
    return {"path": norm or "/", "entries": entries}


@router.get("/cat")
def cat(
    path: str = Query(..., description="File path, e.g. 'people/joyboy/profile.md'."),
    store: MemoryStore = Depends(get_store),
) -> dict:
    norm = _validated(path)
    if not norm:
        raise errors.bad_request("cat requires a file path.", code="invalid_path")
    content = store.read(norm)
    if content is None:
        if store.dir_exists(norm):
            raise errors.bad_request(f"'{norm}' is a directory, not a file.", code="is_directory")
        raise errors.not_found(f"No such file: {norm}")
    return {"path": norm, "content": content}


@router.get("/grep")
def grep(
    pattern: str = Query(..., min_length=1, description="Regular expression to search for."),
    path: str = Query("", description="Restrict search to this subtree."),
    ignore_case: bool = Query(True),
    store: MemoryStore = Depends(get_store),
) -> dict:
    norm = _validated(path)
    try:
        regex = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
    except re.error as e:
        raise errors.bad_request(f"Invalid regex: {e}", code="invalid_regex")

    files = store.list_all(norm)
    if len(files) > settings.grep_max_files:
        raise errors.bad_request(
            f"Too many files to grep ({len(files)}); narrow the path.", code="too_many_files"
        )

    matches = []
    for f in files:
        content = store.read(f.key)
        if content is None:
            continue
        lines = content.splitlines()
        # Search only the markdown body, not the YAML frontmatter block —
        # frontmatter hits (paths, timestamps) are noise, not memories.
        # Line numbers stay absolute so they line up with `cat` output.
        body_start = 0
        if lines and lines[0].strip() == "---":
            for j in range(1, len(lines)):
                if lines[j].strip() == "---":
                    body_start = j + 1
                    break
        for i, line in enumerate(lines[body_start:], start=body_start + 1):
            if regex.search(line):
                matches.append({"file": f.key, "line_number": i, "line": line.strip()})
    return {"pattern": pattern, "path": norm or "/", "match_count": len(matches), "matches": matches}


def _file_entry(f, base: str) -> dict:
    name = f.key[len(base):] if base and f.key.startswith(base) else f.key
    return {"name": name, "type": "file", "size": f.size, "updated_at": f.updated_at}
