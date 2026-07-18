"""Object-storage wrapper exposing a file-tree view over an S3-compatible bucket.

Keys ARE the tree: "people/joyboy/profile.md". Directories are implicit
(derived from key prefixes), exactly like S3 semantics.
"""
from dataclasses import dataclass

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.config import settings


@dataclass
class ObjectInfo:
    key: str
    size: int
    updated_at: str


class MemoryStore:
    def __init__(self, bucket: str | None = None):
        self.bucket = bucket or settings.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            config=Config(signature_version="s3v4", retries={"max_attempts": 3}),
            region_name="us-east-1",
        )

    # -- file ops ------------------------------------------------------------

    def read(self, path: str) -> str | None:
        try:
            resp = self.client.get_object(Bucket=self.bucket, Key=path)
        except ClientError as e:
            if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return None
            raise
        return resp["Body"].read().decode("utf-8")

    def write(self, path: str, content: str) -> None:
        self.client.put_object(
            Bucket=self.bucket, Key=path, Body=content.encode("utf-8"), ContentType="text/markdown"
        )

    def exists(self, path: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=path)
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return False
            raise

    # -- tree ops ------------------------------------------------------------

    def list_dir(self, prefix: str) -> tuple[list[str], list[ObjectInfo]]:
        """One level of the tree: (subdirectories, files) under `prefix`."""
        norm = f"{prefix}/" if prefix else ""
        paginator = self.client.get_paginator("list_objects_v2")
        dirs: list[str] = []
        files: list[ObjectInfo] = []
        for page in paginator.paginate(Bucket=self.bucket, Prefix=norm, Delimiter="/"):
            for cp in page.get("CommonPrefixes", []):
                dirs.append(cp["Prefix"].rstrip("/").split("/")[-1])
            for obj in page.get("Contents", []):
                if obj["Key"] == norm:  # skip directory placeholder objects
                    continue
                files.append(
                    ObjectInfo(
                        key=obj["Key"],
                        size=obj["Size"],
                        updated_at=obj["LastModified"].isoformat(),
                    )
                )
        return sorted(dirs), sorted(files, key=lambda f: f.key)

    def list_all(self, prefix: str = "") -> list[ObjectInfo]:
        """Every file under `prefix`, recursively."""
        norm = f"{prefix}/" if prefix else ""
        paginator = self.client.get_paginator("list_objects_v2")
        files: list[ObjectInfo] = []
        for page in paginator.paginate(Bucket=self.bucket, Prefix=norm):
            for obj in page.get("Contents", []):
                files.append(
                    ObjectInfo(
                        key=obj["Key"],
                        size=obj["Size"],
                        updated_at=obj["LastModified"].isoformat(),
                    )
                )
        return sorted(files, key=lambda f: f.key)

    def dir_exists(self, prefix: str) -> bool:
        if prefix == "":
            return True
        resp = self.client.list_objects_v2(Bucket=self.bucket, Prefix=f"{prefix}/", MaxKeys=1)
        return resp.get("KeyCount", 0) > 0


def get_store() -> MemoryStore:
    return MemoryStore()
