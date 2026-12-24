from collections.abc import Iterator

import httpx
import pytest

from dlsite_organizer import __version__
from dlsite_organizer.services.cover import CoverService

ONE_PIXEL_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\x0dIDAT"
    b"\x08\xd7c\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99\x1d\x00\x00"
    b"\x00\x00IEND\xaeB\x60\x82"
)


URL = "https://example.test/cover.png"


def _respond_with(monkeypatch, response: httpx.Response) -> list[httpx.Request]:
    requests: list[httpx.Request] = []
    client = httpx.Client

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return response

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handle), **kw)
    )
    return requests


def test_cover_at_size_limit_is_cached_for_the_matching_url(monkeypatch) -> None:
    requests = _respond_with(
        monkeypatch,
        httpx.Response(200, headers={"Content-Type": "image/png"}, content=ONE_PIXEL_PNG),
    )
    service = CoverService(max_bytes=len(ONE_PIXEL_PNG))
    assert service.fetch_for_work("rj010000", URL) == ONE_PIXEL_PNG
    assert requests[0].headers["User-Agent"] == f"dlsite-organizer/{__version__}"
    assert service.cached_cover_for("RJ010000", url=URL) == ONE_PIXEL_PNG
    assert service.cached_cover_for("RJ010000", url=URL + "?updated") is None
    assert len(requests) == 1


class _Stream(httpx.SyncByteStream):
    def __init__(self, *, interrupt: bool = False) -> None:
        self.read_count = 0
        self.closed = False
        self.interrupt = interrupt

    def __iter__(self) -> Iterator[bytes]:
        for _ in range(12):
            self.read_count += 1
            yield b"abcd"
            if self.interrupt:
                raise httpx.ReadError("connection interrupted")

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize(
    ("headers", "chunks"),
    [
        ({"Content-Type": "image/png", "Content-Length": "48"}, 0),
        ({"Content-Type": "text/html"}, 0),
        ({"Content-Type": "image/png"}, 3),
        ({"Content-Type": "image/png", "Content-Length": "7"}, 3),
    ],
)
def test_stop_reading_oversize_or_non_image_body(monkeypatch, headers, chunks):
    body = _Stream()
    _respond_with(monkeypatch, httpx.Response(200, stream=body, headers=headers))
    service = CoverService(max_bytes=8)
    service.remember_cached_cover("RJ000001", b"old")
    assert service.fetch_for_work("RJ000001", URL) is None
    assert body.read_count == chunks
    assert body.closed
    assert service.cached_cover_for("RJ000001") == b"old"


def test_interrupted_cover_is_not_cached(monkeypatch):
    body = _Stream(interrupt=True)
    _respond_with(
        monkeypatch, httpx.Response(200, headers={"Content-Type": "image/png"}, stream=body)
    )
    service = CoverService()
    assert service.fetch_for_work("RJ000001", URL) is None
    assert service.cached_cover_for("RJ000001") is None
    assert body.closed


def test_cover_budget_counts_replacements_and_evicts_least_recently_viewed():
    service = CoverService(cache_bytes=8)
    service.remember_cached_cover("RJ000001", b"123456")
    service.remember_cached_cover("rj000001", b"abc")
    service.remember_cached_cover("RJ000002", b"12345")
    assert service.cached_cover_for("RJ000001") == b"abc"
    service.remember_cached_cover("RJ000003", b"1234")
    assert service.cached_cover_for("RJ000002") is None
    assert service.cached_cover_for("RJ000001") == b"abc"
    assert service.cached_cover_for("RJ000003") == b"1234"
    service.remember_cached_cover("RJ000004", b"123456789")
    assert service.cached_cover_for("RJ000004") is None
    assert service.cached_cover_for("RJ000003") == b"1234"
