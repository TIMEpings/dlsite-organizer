"""Optional streamed cover downloads and a bounded, process-local image cache."""

from __future__ import annotations

import logging
from collections import OrderedDict
from io import BytesIO
from threading import Lock

import httpx

from dlsite_organizer import application_user_agent

logger = logging.getLogger(__name__)

_MAX_ENTRIES = 256


class CoverService:
    """Share recently used covers between lookup, history and local review."""

    def __init__(
        self,
        timeout_seconds: float = 10.0,
        max_bytes: int = 10_000_000,
        *,
        cache_bytes: int = 32 * 1024 * 1024,
    ) -> None:
        self._timeout = timeout_seconds
        self._max_bytes = max_bytes
        self._cache_bytes = cache_bytes
        self._used_bytes = 0
        self._covers: OrderedDict[str, tuple[bytes, str | None]] = OrderedDict()
        self._lock = Lock()

    def fetch(self, url: str, *, workno: str | None = None) -> bytes | None:
        """Read only an admissible image and cache it once the stream completes."""
        try:
            with (
                httpx.Client(
                    timeout=self._timeout,
                    follow_redirects=True,
                    headers={"User-Agent": application_user_agent(), "Accept-Encoding": "identity"},
                ) as client,
                client.stream("GET", url) as response,
            ):
                response.raise_for_status()
                if not response.headers.get("content-type", "").lower().startswith("image/"):
                    return None
                length = response.headers.get("content-length")
                if length is not None and int(length) > self._max_bytes:
                    return None

                # Chunked and compressed responses may have no useful advertised size.
                output = BytesIO()
                for chunk in response.iter_bytes():
                    if output.tell() + len(chunk) > self._max_bytes:
                        return None
                    output.write(chunk)
                content = output.getvalue()
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
            logger.info("Cover download failed for %s", workno, exc_info=True)
            return None
        if workno and content:
            self._remember(workno, content, url)
        return content or None

    def fetch_for_work(self, workno: str, url: str) -> bytes | None:
        return self.fetch(url, workno=workno)

    def remember_cached_cover(self, workno: str, content: bytes) -> None:
        """Remember already-retrieved cover bytes without performing any I/O."""
        self._remember(workno, bytes(content), None)

    def _remember(self, workno: str, content: bytes, url: str | None) -> None:
        if not content or len(content) > self._cache_bytes:
            return
        key = workno.strip().upper()
        with self._lock:
            previous = self._covers.pop(key, None)
            if previous is not None:
                self._used_bytes -= len(previous[0])
            self._covers[key] = (content, url)
            self._used_bytes += len(content)
            while self._used_bytes > self._cache_bytes or len(self._covers) > _MAX_ENTRIES:
                _, (evicted, _) = self._covers.popitem(last=False)
                self._used_bytes -= len(evicted)

    def cached_cover_for(self, workno: str, *, url: str | None = None) -> bytes | None:
        """Read without network or disk access, including during history navigation."""
        key = workno.strip().upper()
        with self._lock:
            cached = self._covers.get(key)
            if cached is None:
                return None
            content, cached_url = cached
            if url is not None and cached_url not in (None, url):
                return None
            self._covers.move_to_end(key)
            return content
