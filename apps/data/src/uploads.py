"""Files uploaded through the import form, which arrive as `upload:<id>/<filename>`
sources.

The web receives each upload (tus, `apps/web/src/lib/server/uploads.ts`) and
stores it as `uploads/<organization_id>/<upload_id>/<filename>`: in the
deployment's bucket, or under `_LOCAL_UPLOADS_DIR` where no bucket is configured
(dev). The key ends in the file's own name so importers read its format from the
extension, as they do for any source. Uploads are only ever looked up under the
importing org, so one org can't import another's. tus keeps a record beside each
file (`.info` in the bucket, `.json` on disk), removed along with it.
"""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from src.importers.base import redact_source
from src.settings import get_settings

if TYPE_CHECKING:
    from collections.abc import Mapping

    from src.settings import StorageConfig

logger = logging.getLogger("uvicorn")

# The filename is part of a storage key, so it can't be a path: no separators,
# and not `.` or `..`.
_UPLOAD_SOURCE = re.compile(r"^upload:([0-9a-fA-F-]{36})/([^/\\]+)$")

# Where dev keeps uploads; the web writes to the same path.
_LOCAL_UPLOADS_DIR = Path(tempfile.gettempdir()) / "turf-tools-uploads"

# How long the link the import reads a bucket upload through stays valid: past
# the longest a source read takes.
_LINK_SECONDS = 12 * 60 * 60

# Uploads nobody imported (a tab closed mid-upload or before importing) go after
# a week: long past any real upload or queued import, and tus stops resuming an
# upload after a day.
_STALE_AFTER = timedelta(days=7)
_SWEEP_EVERY_SECONDS = 60 * 60
_last_swept: float | None = None


def parse_upload_source(source: str) -> tuple[str, str] | None:
    """The upload's id and filename when `source` is an uploaded file, else None."""
    match = _UPLOAD_SOURCE.match(source.strip())
    if not match or match.group(2) in (".", ".."):
        return None
    return match.group(1).lower(), match.group(2)


def _upload_key(organization_id: str, upload_id: str, filename: str) -> str:
    return f"uploads/{organization_id}/{upload_id}/{filename}"


def _s3_client(storage: StorageConfig):
    """A client for the deployment's bucket, configured as DuckDB's secret is
    (`_create_or_replace_s3_secret`): an explicit endpoint with a static key
    pair, or AWS's own credential chain."""
    import boto3
    from botocore.config import Config

    if not storage.endpoint:
        return boto3.client("s3", config=Config(signature_version="s3v4"))
    return boto3.client(
        "s3",
        endpoint_url=storage.endpoint,
        region_name=storage.region,
        aws_access_key_id=storage.access_key_id or None,
        aws_secret_access_key=storage.secret_access_key or None,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "virtual" if storage.url_style == "vhost" else "path"},
        ),
    )


def _upload_keys(sources: Mapping[str, str], organization_id: str) -> dict[str, str]:
    """Storage key per source key, for the sources that are uploaded files."""
    return {
        key: _upload_key(organization_id, *parsed)
        for key, source in sources.items()
        if (parsed := parse_upload_source(source))
    }


def resolve_upload_sources(sources: Mapping[str, str], organization_id: str, storage: StorageConfig) -> dict[str, str]:
    """`sources` with each uploaded file replaced by something the importers
    read like any other source: a time-limited link into the bucket, or the
    local path in dev."""
    resolved = dict(sources)
    client = None
    for key, object_key in _upload_keys(sources, organization_id).items():
        if not storage.bucket:
            resolved[key] = str(_LOCAL_UPLOADS_DIR / object_key)
            continue
        client = client or _s3_client(storage)
        resolved[key] = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": storage.bucket, "Key": object_key},
            ExpiresIn=_LINK_SECONDS,
        )
    return resolved


def name_uploads_in_error(error: Exception, sources: Mapping[str, str], resolved: Mapping[str, str]) -> None:
    """Rewrite `error`'s message to name each uploaded file as the person who
    uploaded it knows it, in place of where it's stored."""
    if len(error.args) != 1 or not isinstance(error.args[0], str):
        return
    message = error.args[0]
    for key, source in sources.items():
        parsed = parse_upload_source(source)
        if parsed and key in resolved:
            for stored in (resolved[key], redact_source(resolved[key])):
                message = message.replace(stored, parsed[1])
    error.args = (message,)


def delete_uploads(sources: Mapping[str, str], organization_id: str, storage: StorageConfig) -> None:
    """Remove the uploaded files among `sources` and tus's records of them. Safe
    to repeat: a file already gone is skipped. Never raises: a file left behind
    is only storage, and must not fail an import or hide why one failed."""
    keys = list(_upload_keys(sources, organization_id).values())
    if not keys:
        return
    try:
        if not storage.bucket:
            for key in keys:
                path = _LOCAL_UPLOADS_DIR / key
                path.unlink(missing_ok=True)
                path.with_name(f"{path.name}.json").unlink(missing_ok=True)
                # The upload's own folder (`<upload_id>/`), now empty.
                if path.parent.exists() and not any(path.parent.iterdir()):
                    path.parent.rmdir()
        else:
            # One at a time: a batch delete carries checksum headers that not every
            # S3-compatible provider accepts, and an import has at most a few files.
            client = _s3_client(storage)
            for key in keys:
                for object_key in (key, f"{key}.info"):
                    client.delete_object(Bucket=storage.bucket, Key=object_key)
    except Exception:
        logger.warning("Couldn't remove uploaded import files %s", keys, exc_info=True)


async def sweep_stale_uploads() -> None:
    """Maintenance sweep: delete what's sat under `uploads/` in the bucket for
    over a week. At most hourly, as maintenance ticks every few seconds. Dev's
    uploads are left to its temp directory."""
    global _last_swept
    now = time.monotonic()
    if _last_swept is not None and now - _last_swept < _SWEEP_EVERY_SECONDS:
        return
    _last_swept = now
    storage = get_settings().storage
    if storage.bucket:
        cutoff = datetime.now(UTC) - _STALE_AFTER
        await asyncio.to_thread(delete_stale_uploads, _s3_client(storage), storage.bucket, cutoff)


def delete_stale_uploads(client, bucket: str, cutoff: datetime) -> None:
    """Delete objects under `uploads/` last written before `cutoff`, and abort
    multipart uploads there started before it."""
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="uploads/"):
        for obj in page.get("Contents", []):
            if obj["LastModified"] < cutoff:
                client.delete_object(Bucket=bucket, Key=obj["Key"])
    for page in client.get_paginator("list_multipart_uploads").paginate(Bucket=bucket, Prefix="uploads/"):
        for upload in page.get("Uploads", []):
            if upload["Initiated"] < cutoff:
                client.abort_multipart_upload(Bucket=bucket, Key=upload["Key"], UploadId=upload["UploadId"])
