"""Source-read failures reach the admin as something actionable.

`SourceUnreadableError`'s message lands verbatim in `dataset_versions.error` and
is rendered in the UI. A failure to download a source gets a fixed message for
its cause; any other failure (a file that isn't what it claims to be) surfaces
the reader's own error. Links are served by a local HTTP server.
"""

from __future__ import annotations

import http.server
import re
import socket
import threading
from typing import TYPE_CHECKING

import pytest

import duckdb
from src.importers.base import InvalidImportSourcesError, SourceUnreadableError, is_readable_source, redact_source
from src.importers.ny_voter_file import NyVoterFileImporter
from src.importers.streams import check_source_exists, source_chunks, stream_text_to_table

if TYPE_CHECKING:
    from collections.abc import Iterator

CSV = b"a,b\n1,2\n3,4\n"


class _Handler(http.server.BaseHTTPRequestHandler):
    """`/ok.csv` serves `CSV`; `/status/<code>` answers with that status;
    `/drops.csv` promises more bytes than it sends, then closes."""

    def do_GET(self) -> None:
        if self.path.startswith("/ok.csv"):
            self._send(200, CSV)
        elif self.path.startswith("/status/"):
            self._send(int(self.path.split("/")[2].split("?")[0]), b"<Error/>")
        elif self.path.startswith("/drops.csv"):
            self.send_response(200)
            self.send_header("Content-Length", str(len(CSV) * 100))
            self.end_headers()
            self.wfile.write(CSV)
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_RDWR)
        else:
            self._send(404, b"")

    def _send(self, code: int, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture(scope="module")
def server() -> Iterator[str]:
    """Base URL of a local server running `_Handler`."""
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


@pytest.fixture()
def closed_port() -> int:
    """A local port nothing listens on."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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
    with pytest.raises(SourceUnreadableError, match="File not found"):
        NyVoterFileImporter().load({"file": "/nope/not-here.parquet"}, "irrelevant", None, _Progress())


def test_a_readable_file_that_isnt_what_it_claims_surfaces_the_readers_error(conn, tmp_path) -> None:
    not_parquet = tmp_path / "voters.parquet"
    not_parquet.write_text("this is not a parquet file", encoding="utf-8")

    with pytest.raises(duckdb.Error):
        NyVoterFileImporter().load({"file": str(not_parquet)}, "ny_voter_file_v1", conn, _Progress())


def test_a_readable_link_passes_the_check(server) -> None:
    check_source_exists(f"{server}/ok.csv")


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (403, "was refused (HTTP 403). Check that the file exists"),
        (401, "was refused (HTTP 401)"),
        (404, "No file was found at"),
        (500, "failed with HTTP 500."),
    ],
)
def test_a_link_that_answers_with_an_error_gets_a_message_for_its_status(server, code, expected) -> None:
    with pytest.raises(SourceUnreadableError, match=re.escape(expected)):
        check_source_exists(f"{server}/status/{code}")


def test_a_link_nothing_answers_at_says_so(closed_port) -> None:
    with pytest.raises(SourceUnreadableError, match="Couldn't connect to import the file"):
        check_source_exists(f"http://127.0.0.1:{closed_port}/voters.csv")


def test_a_download_that_drops_partway_says_so(server) -> None:
    with pytest.raises(SourceUnreadableError, match="dropped while importing"):
        for _ in source_chunks(f"{server}/drops.csv"):
            pass


def test_a_source_that_drops_mid_stream_is_reported_over_duckdbs_view_of_it(server, conn) -> None:
    # The cut-off stream can look like a short or malformed CSV to DuckDB; the
    # download failure is what the admin needs to see.
    url = f"{server}/drops.csv"
    with pytest.raises(SourceUnreadableError, match="dropped while importing"):
        stream_text_to_table(
            lambda: source_chunks(url),
            lambda path: f"SELECT * FROM read_csv('{path}', header=true, all_varchar=true)",
            "t",
            conn,
            encoding="utf-8",
        )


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


def test_error_message_never_carries_the_raw_source(server, conn) -> None:
    # The message lands in `dataset_versions.error` and renders in the UI, so a
    # presigned source must not survive into it.
    presigned = f"{server}/status/403/voters.parquet?X-Amz-Signature=deadbeefcafe"
    with pytest.raises(SourceUnreadableError) as excinfo:
        NyVoterFileImporter().load({"file": presigned}, "ny_voter_file_v1", conn, _Progress())

    message = str(excinfo.value)
    assert "X-Amz-Signature" not in message
    assert "deadbeefcafe" not in message
    assert f"{server}/status/403/voters.parquet" in message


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
