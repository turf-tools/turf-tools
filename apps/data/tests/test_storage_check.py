"""`check_storage_writable` turns a storage misconfiguration into a message
naming the settings to check. Its write goes through a real DuckDB S3 secret
pointed at a local server that answers every request with a chosen status."""

from __future__ import annotations

import http.server
import re
import socket
import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

import duckdb
from src.duckdb import StorageUnwritableError, check_storage_writable
from src.settings import StorageConfig

if TYPE_CHECKING:
    from collections.abc import Iterator


def _handler(code: int) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            body = b"<Error><Code>Refused</Code></Error>"
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_GET(self) -> None:
            self._answer()

        def do_HEAD(self) -> None:
            self._answer()

        def do_PUT(self) -> None:
            self._answer()

        def do_POST(self) -> None:
            self._answer()

        def log_message(self, *args: object) -> None:
            pass

    return Handler


def _s3_conn(port: int) -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect()
    conn.install_extension("httpfs")
    conn.load_extension("httpfs")
    conn.execute("SET http_retries = 0")
    conn.execute(
        "CREATE SECRET s3_secret (TYPE S3, KEY_ID 'k', SECRET 's', "
        f"ENDPOINT '127.0.0.1:{port}', URL_STYLE 'path', USE_SSL false, SCOPE 's3://bucket')"
    )
    return conn


@pytest.fixture()
def answering() -> Iterator[callable]:
    """Start a server answering every request with a given status; yields a
    function from status to a connection whose S3 secret points at it."""
    servers: list[http.server.ThreadingHTTPServer] = []

    def start(code: int) -> duckdb.DuckDBPyConnection:
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _handler(code))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append(httpd)
        return _s3_conn(httpd.server_address[1])

    yield start
    for httpd in servers:
        httpd.shutdown()


def _settings(bucket: str) -> SimpleNamespace:
    return SimpleNamespace(storage=SimpleNamespace(bucket=bucket))


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (403, "The storage bucket 'bucket' refused a test write (HTTP 403). Check STORAGE_ACCESS_KEY_ID"),
        (401, "refused a test write (HTTP 401)"),
        (404, "The storage bucket 'bucket' wasn't found (HTTP 404). Check STORAGE_BUCKET and STORAGE_ENDPOINT_URL."),
        (400, "The storage bucket 'bucket' returned HTTP 400 for a test write."),
    ],
)
def test_a_refused_write_gets_a_message_for_its_status(answering, code, expected) -> None:
    with pytest.raises(StorageUnwritableError, match=re.escape(expected)):
        check_storage_writable(answering(code), _settings("bucket"))


def test_an_endpoint_nothing_answers_at_surfaces_duckdbs_error() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(StorageUnwritableError, match="Couldn't write a test file to the storage bucket 'bucket': "):
        check_storage_writable(_s3_conn(port), _settings("bucket"))


def test_local_storage_is_not_checked() -> None:
    # No bucket means the lake is on local disk; nothing to write to.
    check_storage_writable(duckdb.connect(), _settings(""))


@pytest.mark.parametrize(
    ("endpoint_url", "endpoint"),
    [
        ("", ""),
        ("nyc3.digitaloceanspaces.com", "https://nyc3.digitaloceanspaces.com"),
        ("http://localhost:9000", "http://localhost:9000"),
    ],
)
def test_storage_endpoint_is_a_full_url(endpoint_url: str, endpoint: str) -> None:
    assert StorageConfig(endpoint_url=endpoint_url).endpoint == endpoint
