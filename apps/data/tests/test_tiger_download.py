"""TIGER downloads: retries when Census throttles, and never caches a partial file."""

from __future__ import annotations

import io
import urllib.error
from email.message import Message

import pytest

from src.dags import tiger


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _http_error(code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://example.test", code, "error", headers, None)


def _serve(monkeypatch, outcomes: list) -> list[float]:
    """Make each download attempt take the next outcome (an error to raise, or
    bytes to return); returns the waits slept between attempts."""
    waits: list[float] = []

    def urlopen(_req):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _Response(outcome)

    monkeypatch.setattr(tiger.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(tiger.time, "sleep", waits.append)
    return waits


def test_a_throttled_download_is_retried(monkeypatch, tmp_path) -> None:
    waits = _serve(monkeypatch, [_http_error(429), _http_error(429, retry_after="5"), b"zip bytes"])
    target = tmp_path / "county.zip"
    tiger._download("https://example.test/county.zip", target)
    assert target.read_bytes() == b"zip bytes"
    assert waits == [2.0, 5.0]
    assert not (tmp_path / "county.zip.part").exists()


def test_other_errors_fail_at_once(monkeypatch, tmp_path) -> None:
    waits = _serve(monkeypatch, [_http_error(404)])
    with pytest.raises(urllib.error.HTTPError):
        tiger._download("https://example.test/county.zip", tmp_path / "county.zip")
    assert waits == []


def test_throttling_that_persists_fails_without_caching(monkeypatch, tmp_path) -> None:
    _serve(monkeypatch, [_http_error(429)] * tiger._DOWNLOAD_ATTEMPTS)
    target = tmp_path / "county.zip"
    with pytest.raises(urllib.error.HTTPError):
        tiger._download("https://example.test/county.zip", target)
    assert not target.exists()


def test_an_interrupted_download_is_not_cached(monkeypatch, tmp_path) -> None:
    class _Broken(_Response):
        def read(self, *_):
            raise ConnectionResetError

    monkeypatch.setattr(tiger.urllib.request, "urlopen", lambda _req: _Broken(b""))
    target = tmp_path / "county.zip"
    with pytest.raises(ConnectionResetError):
        tiger._download("https://example.test/county.zip", target)
    assert not target.exists()
