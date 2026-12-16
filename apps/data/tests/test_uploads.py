"""Uploaded import files: `upload:` sources resolve to something the importers
read, scoped to the importing org and ending in the file's own name, and are
removed afterwards."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest

from src import uploads
from src.importers.base import SourceUnreadableError, redact_source
from src.settings import StorageConfig
from src.uploads import (
    delete_stale_uploads,
    delete_uploads,
    name_uploads_in_error,
    parse_upload_source,
    resolve_upload_sources,
)

if TYPE_CHECKING:
    from pathlib import Path

UPLOAD = "0b6e5c8e-3f1a-4c2d-9e8f-1a2b3c4d5e6f"
ORG = "11111111-2222-3333-4444-555555555555"
NO_BUCKET = StorageConfig(bucket="")
BUCKET = StorageConfig(
    bucket="deployment",
    endpoint_url="nyc3.digitaloceanspaces.com",
    access_key_id="key",
    secret_access_key="secret",
    region="nyc3",
)


@pytest.fixture
def local_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(uploads, "_LOCAL_UPLOADS_DIR", tmp_path)
    return tmp_path


def test_upload_sources_are_recognized() -> None:
    assert parse_upload_source(f"upload:{UPLOAD}/NY voters.zip") == (UPLOAD, "NY voters.zip")
    assert parse_upload_source("https://example.com/voters.zip") is None
    assert parse_upload_source("/data/voters.csv") is None
    assert parse_upload_source("upload:not-an-id/voters.zip") is None


def test_an_upload_filename_cannot_be_a_path() -> None:
    assert parse_upload_source(f"upload:{UPLOAD}/../other/voters.csv") is None
    assert parse_upload_source(f"upload:{UPLOAD}/..") is None
    assert parse_upload_source(f"upload:{UPLOAD}/a\\b.csv") is None


def test_uploads_resolve_under_the_org_and_keep_their_name(local_dir: Path) -> None:
    sources = {"file": f"upload:{UPLOAD}/voters.csv", "history": "https://example.com/history.zip"}
    resolved = resolve_upload_sources(sources, ORG, NO_BUCKET)
    assert resolved == {
        "file": str(local_dir / "uploads" / ORG / UPLOAD / "voters.csv"),
        "history": "https://example.com/history.zip",
    }


def test_bucket_uploads_resolve_to_a_signed_link_ending_in_the_name() -> None:
    link = resolve_upload_sources({"file": f"upload:{UPLOAD}/voters.zip"}, ORG, BUCKET)["file"]
    parts = urlsplit(link)
    assert parts.scheme == "https"
    assert parts.netloc == "nyc3.digitaloceanspaces.com"
    assert parts.path == f"/deployment/uploads/{ORG}/{UPLOAD}/voters.zip"
    assert "X-Amz-Signature=" in parts.query


@pytest.mark.parametrize("storage", [NO_BUCKET, BUCKET])
def test_errors_name_the_uploaded_file(storage: StorageConfig) -> None:
    sources = {"file": f"upload:{UPLOAD}/photo.png"}
    resolved = resolve_upload_sources(sources, ORG, storage)
    error = SourceUnreadableError(f"{redact_source(resolved['file'])!r} must be a .csv file.")
    name_uploads_in_error(error, sources, resolved)
    assert str(error) == "'photo.png' must be a .csv file."


def test_delete_removes_the_upload_its_record_and_folder_and_can_repeat(local_dir: Path) -> None:
    folder = local_dir / "uploads" / ORG / UPLOAD
    folder.mkdir(parents=True)
    (folder / "voters.csv").write_bytes(b"a,b\n")
    (folder / "voters.csv.json").write_text("{}")
    other = local_dir / "uploads" / ORG / "ffffffff-ffff-ffff-ffff-ffffffffffff" / "kept.csv"
    other.parent.mkdir()
    other.write_bytes(b"kept")
    sources = {"file": f"upload:{UPLOAD}/voters.csv", "history": "https://example.com/h.zip"}

    delete_uploads(sources, ORG, NO_BUCKET)
    delete_uploads(sources, ORG, NO_BUCKET)

    assert not folder.exists()
    assert other.exists()


class _Bucket:
    """Stands in for the S3 client: lists what it holds, records what's removed."""

    def __init__(self, objects: dict[str, datetime], multipart: dict[str, datetime]) -> None:
        self.objects, self.multipart = objects, multipart
        self.deleted: list[str] = []
        self.aborted: list[str] = []

    def get_paginator(self, operation: str):
        bucket = self

        class _Paginator:
            def paginate(self, Bucket: str, Prefix: str):  # noqa: N803 — boto3's argument names
                if operation == "list_objects_v2":
                    held = bucket.objects.items()
                    yield {"Contents": [{"Key": k, "LastModified": t} for k, t in held if k.startswith(Prefix)]}
                else:
                    held = bucket.multipart.items()
                    yield {
                        "Uploads": [
                            {"Key": k, "UploadId": f"id-{k}", "Initiated": t} for k, t in held if k.startswith(Prefix)
                        ]
                    }

        return _Paginator()

    def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
        self.deleted.append(Key)

    def abort_multipart_upload(self, Bucket: str, Key: str, UploadId: str) -> None:  # noqa: N803
        self.aborted.append(Key)


def test_stale_uploads_are_removed_and_recent_ones_kept() -> None:
    now = datetime.now(UTC)
    old, recent = now - timedelta(days=8), now - timedelta(hours=2)
    bucket = _Bucket(
        objects={
            f"uploads/{ORG}/a/voters.csv": old,
            f"uploads/{ORG}/a/voters.csv.info": old,
            f"uploads/{ORG}/b/voters.csv": recent,
            "ducklake/old.parquet": old,
        },
        multipart={f"uploads/{ORG}/c/big.zip": old, f"uploads/{ORG}/d/big.zip": recent},
    )

    delete_stale_uploads(bucket, "deployment", now - timedelta(days=7))

    assert sorted(bucket.deleted) == [f"uploads/{ORG}/a/voters.csv", f"uploads/{ORG}/a/voters.csv.info"]
    assert bucket.aborted == [f"uploads/{ORG}/c/big.zip"]
