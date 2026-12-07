"""Source-read failures reach the admin as something actionable.

`SourceUnreadableError`'s message lands verbatim in `dataset_versions.error` and
is rendered in the UI, so these pin the two ways a bad source shows up: a local
path that isn't there, and anything the driver refuses to read (a bad URL being
the common case — exercised here with an unreadable file, since it fails in the
same place without needing the network).
"""

from __future__ import annotations

import pytest

from src.importers.base import InvalidImportSourcesError, SourceUnreadableError, is_readable_source, redact_source
from src.importers.ny_voter_file import NyVoterFileImporter

# A presigned URL and a credential-in-URI, the two shapes that make a raw source
# string a secret.
PRESIGNED = (
    "https://bucket.example.com/scratch/voters.parquet"
    "?X-Amz-Credential=AKIAEXAMPLE%2F20260802%2Fus-east-1&X-Amz-Signature=deadbeefcafe"
)
CREDENTIALED = "https://AKIAEXAMPLE:sUp3rS3cr3t@bucket.example.com/scratch/voters.parquet"


class _Progress:
    def __init__(self) -> None:
        self.steps = 0

    def advance(self, n: int = 1) -> None:
        self.steps += n


def test_missing_local_source_fails_before_touching_the_catalog() -> None:
    # No connection needed: the up-front check runs before any schema work.
    with pytest.raises(SourceUnreadableError, match="Import source not found"):
        NyVoterFileImporter().load({"file": "/nope/not-here.parquet"}, "irrelevant", None, _Progress())


def test_unreadable_source_is_wrapped_rather_than_surfacing_driver_text(conn, tmp_path) -> None:
    not_parquet = tmp_path / "voters.parquet"
    not_parquet.write_text("this is not a parquet file", encoding="utf-8")

    with pytest.raises(SourceUnreadableError) as excinfo:
        NyVoterFileImporter().load({"file": str(not_parquet)}, "ny_voter_file_v1", conn, _Progress())

    message = str(excinfo.value)
    assert str(not_parquet) in message
    assert "Check that it exists and is reachable." in message
    # The driver's own wording stays off the user-facing message but remains on
    # the chain, so the job log keeps the real diagnosis.
    assert excinfo.value.__cause__ is not None


def test_redact_source_drops_presigned_query_but_keeps_the_file_identifiable() -> None:
    redacted = redact_source(PRESIGNED)

    assert redacted == "https://bucket.example.com/scratch/voters.parquet"
    assert "X-Amz-Signature" not in redacted
    assert "deadbeefcafe" not in redacted


def test_redact_source_drops_credentials_embedded_in_the_uri() -> None:
    redacted = redact_source(CREDENTIALED)

    assert redacted == "https://bucket.example.com/scratch/voters.parquet"
    assert "sUp3rS3cr3t" not in redacted
    assert "AKIAEXAMPLE" not in redacted


def test_redact_source_leaves_local_paths_alone() -> None:
    assert redact_source("/data/voters.parquet") == "/data/voters.parquet"


def test_error_message_never_carries_the_raw_source(conn) -> None:
    # The message lands in `dataset_versions.error` and renders in the UI, so a
    # presigned source must not survive into it.
    with pytest.raises(SourceUnreadableError) as excinfo:
        NyVoterFileImporter().load({"file": PRESIGNED}, "ny_voter_file_v1", conn, _Progress())

    message = str(excinfo.value)
    assert "X-Amz-Signature" not in message
    assert "deadbeefcafe" not in message
    assert "bucket.example.com/scratch/voters.parquet" in message


def test_missing_required_source_is_rejected_before_anything_is_read() -> None:
    with pytest.raises(InvalidImportSourcesError, match="Missing Voter file"):
        NyVoterFileImporter().load({"file": "  "}, "irrelevant", None, _Progress())


def test_unknown_source_key_is_rejected() -> None:
    with pytest.raises(InvalidImportSourcesError, match="'history'"):
        NyVoterFileImporter().load(
            {"file": "/nope/not-here.parquet", "history": "/nope/h.txt"}, "irrelevant", None, _Progress()
        )


def test_sources_are_http_links_or_local_paths() -> None:
    assert is_readable_source("https://example.com/voters.parquet")
    assert is_readable_source("http://example.com/voters.parquet")
    assert is_readable_source("/data/voters.parquet")
    assert is_readable_source("~/fixtures/voters.parquet")
    assert is_readable_source("")  # an optional source left blank
    assert not is_readable_source("s3://bucket/voters.parquet")
    assert not is_readable_source("gs://bucket/voters.parquet")


def test_s3_source_is_rejected_before_anything_is_read() -> None:
    with pytest.raises(InvalidImportSourcesError, match="Voter file must be an http:// or https:// link"):
        NyVoterFileImporter().load({"file": "s3://bucket/voters.parquet"}, "irrelevant", None, _Progress())


# A driver refusing our credentials (#126): object storage answers 401/403 and
# DuckDB appends its "Authentication Failure" hint. The admin-facing message
# must say what to actually check — the storage credentials — instead of the
# generic "exists and is reachable" that sends people hunting for a file that
# was fine.
AUTH_403 = (
    "HTTP Error: HTTP GET error reading 'https://bucket.example.com/voters.parquet' "
    "in region '' (HTTP 403 Forbidden)\n\nAccessDenied: Access Denied\n\n"
    "Authentication Failure - this is usually caused by invalid or missing credentials."
)


def test_authentication_failure_message_names_the_credentials_not_the_file() -> None:
    from src.importers.base import unreadable_source_message

    message = unreadable_source_message("https://bucket.example.com/voters.parquet", RuntimeError(AUTH_403))

    assert "refused access" in message
    assert "credentials" in message
    # The generic guidance is what made the original report confusing; it must
    # not ride along on an auth failure.
    assert "exists and is reachable" not in message
    assert "bucket.example.com/voters.parquet" in message


def test_unreadable_source_message_keeps_the_generic_wording_for_other_failures() -> None:
    from src.importers.base import unreadable_source_message

    message = unreadable_source_message("/data/voters.parquet", OSError("connection reset by peer"))

    assert "exists and is reachable" in message
    assert "refused access" not in message


def test_authentication_failure_markers_match_each_driver_wording() -> None:
    from src.importers.base import is_authentication_failure

    assert is_authentication_failure(RuntimeError(AUTH_403))
    assert is_authentication_failure(RuntimeError("HTTP Error: ... (HTTP 401 Unauthorized)"))
    # boto3 via smart_open, on a bad key or signature.
    assert is_authentication_failure(
        RuntimeError("An error occurred (InvalidAccessKeyId) when calling the HeadObject operation")
    )
    assert is_authentication_failure(
        RuntimeError("An error occurred (SignatureDoesNotMatch) when calling the HeadObject operation")
    )
    # A plain unreachable host is not an auth failure.
    assert not is_authentication_failure(OSError("connection reset by peer"))
    assert not is_authentication_failure(RuntimeError("HTTP Error: ... (HTTP 404 Not Found)"))


def test_storage_403_surfaces_as_a_credentials_message_from_the_importer() -> None:
    """A source that answers 403 reaches the admin as a credentials problem.

    Serves the real S3-style `AccessDenied` XML that object storage returns for
    bad credentials and points DuckDB's httpfs at it, so the exact error shape
    from the field report (#126) flows through the importer's wrap-up.
    """
    import http.server
    import socketserver
    import threading

    import duckdb as duckdb_mod

    body = (
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b"<Error><Code>AccessDenied</Code><Message>Access Denied</Message></Error>"
    )

    class _Deny(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 — the handler API is mixedCase
            self._deny()

        def do_HEAD(self) -> None:  # noqa: N802
            self._deny()

        def _deny(self) -> None:
            self.send_response(403)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def log_message(self, *args: object) -> None:  # keep pytest output clean
            pass

    socketserver.TCPServer.allow_reuse_address = True
    server = socketserver.TCPServer(("127.0.0.1", 0), _Deny)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        conn = duckdb_mod.connect()
        conn.install_extension("httpfs")
        conn.load_extension("httpfs")
        conn.execute(f"SET s3_endpoint='127.0.0.1:{port}'")
        conn.execute("SET s3_access_key_id='WRONG'")
        conn.execute("SET s3_secret_access_key='WRONG'")
        conn.execute("SET s3_url_style='path'")
        conn.execute("SET s3_use_ssl=false")

        from src.importers.base import unreadable_source_message

        try:
            conn.execute("SELECT count(*) FROM read_parquet('s3://bucket/voters.parquet')")
            raise AssertionError("the 403 server should have refused the read")
        except duckdb_mod.Error as exc:
            message = unreadable_source_message("s3://bucket/voters.parquet", exc)

        assert "refused access" in message
        assert "credentials" in message
        assert "exists and is reachable" not in message
        # The driver's own diagnosis stays on the chain, not the message.
        conn.close()
    finally:
        server.shutdown()
