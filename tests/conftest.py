"""Shared fixtures: an in-memory object store standing in for MinIO."""
import pytest

from app.services.storage import ObjectInfo


class FakeStore:
    """Dict-backed drop-in for MemoryStore — mirrors S3 prefix semantics."""

    def __init__(self):
        self.files: dict[str, str] = {}

    def read(self, path: str) -> str | None:
        return self.files.get(path)

    def write(self, path: str, content: str) -> None:
        self.files[path] = content

    def exists(self, path: str) -> bool:
        return path in self.files

    def list_all(self, prefix: str = "") -> list[ObjectInfo]:
        norm = f"{prefix}/" if prefix else ""
        return [
            ObjectInfo(key=k, size=len(v), updated_at="2026-01-01T00:00:00+00:00")
            for k, v in sorted(self.files.items())
            if k.startswith(norm)
        ]

    def list_dir(self, prefix: str) -> tuple[list[str], list[ObjectInfo]]:
        norm = f"{prefix}/" if prefix else ""
        dirs: set[str] = set()
        files: list[ObjectInfo] = []
        for k, v in sorted(self.files.items()):
            if not k.startswith(norm):
                continue
            rest = k[len(norm):]
            if "/" in rest:
                dirs.add(rest.split("/")[0])
            else:
                files.append(ObjectInfo(key=k, size=len(v), updated_at="2026-01-01T00:00:00+00:00"))
        return sorted(dirs), files

    def dir_exists(self, prefix: str) -> bool:
        if prefix == "":
            return True
        return any(k.startswith(f"{prefix}/") for k in self.files)


@pytest.fixture
def fake_store() -> FakeStore:
    return FakeStore()
