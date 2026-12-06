"""Staging helper for voter-file uploads from the admin UI."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from src.import_uploads import ImportUploadError, cleanup_staged_import_sources, stage_import_upload
from src.settings import _default_import_uploads_dir


def test_stage_import_upload_writes_file(tmp_path: Path) -> None:
    result = stage_import_upload(
        tmp_path,
        "voters.csv",
        iter([b"County,Voter Registration Number\n", b"FULTON,1\n"]),
    )
    path = Path(result["path"])
    assert path.exists()
    assert path.name == "voters.csv"
    assert path.read_text().startswith("County,")
    assert result["filename"] == "voters.csv"
    assert result["bytes"] == path.stat().st_size
    assert path.is_relative_to(tmp_path)


def test_stage_import_upload_rejects_empty_and_oversize(tmp_path: Path) -> None:
    with pytest.raises(ImportUploadError, match="Empty"):
        stage_import_upload(tmp_path, "voters.csv", iter([]))

    with pytest.raises(ImportUploadError, match="too large"):
        stage_import_upload(tmp_path, "voters.csv", iter([b"abcdef"]), max_bytes=4)


def test_stage_import_upload_strips_path_components(tmp_path: Path) -> None:
    result = stage_import_upload(tmp_path, "../evil.csv", iter([b"x"]))
    assert Path(result["path"]).name == "evil.csv"
    assert Path(result["path"]).is_relative_to(tmp_path)


def test_default_import_uploads_dir_is_under_temp() -> None:
    assert Path(_default_import_uploads_dir()) == Path(tempfile.gettempdir()) / "turf-tools-import-uploads"


def test_cleanup_staged_import_sources_removes_uuid_dir(tmp_path: Path) -> None:
    staged = stage_import_upload(tmp_path, "voters.csv", iter([b"a,b\n"]))
    path = Path(staged["path"])
    staged_dir = path.parent
    assert staged_dir.exists()

    cleanup_staged_import_sources({"file": str(path)}, tmp_path)

    assert not path.exists()
    assert not staged_dir.exists()
    assert tmp_path.exists()


def test_cleanup_staged_import_sources_skips_urls_and_foreign_paths(tmp_path: Path) -> None:
    foreign = tmp_path / "elsewhere"
    foreign.mkdir()
    kept = foreign / "keep.csv"
    kept.write_text("x")
    upload_root = tmp_path / "uploads"
    staged = stage_import_upload(upload_root, "voters.csv", iter([b"y"]))

    cleanup_staged_import_sources(
        {
            "file": str(staged["path"]),
            "history": "https://example.com/history.zip",
            "other": str(kept),
        },
        upload_root,
    )

    assert not Path(staged["path"]).exists()
    assert kept.exists()
