"""HTTP fetching with per-host rate limiting, retries and an optional cache."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from music_rename import __version__
from music_rename.cache import Cache

USER_AGENT = f"music-rename/{__version__} ( https://github.com/yoshio-yzoe/music-rename )"
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class HttpError(Exception):
    def __init__(self, url: str, status: int | None, message: str) -> None:
        super().__init__(f"{message} ({status}) for {redact(url)}" if status else message)
        self.url = url
        self.status = status


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes

    def json(self) -> object:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            msg = f"invalid JSON response: {e}"
            raise ValueError(msg) from e


class Transport(Protocol):
    """Performs one raw HTTP GET. Returns a Response for any HTTP status."""

    def __call__(self, url: str, headers: Mapping[str, str], timeout: float) -> Response: ...


class Fetcher(Protocol):
    def get_json(
        self, url: str, headers: Mapping[str, str] | None = None, *, cache: bool = True
    ) -> object: ...


def redact(url: str) -> str:
    """URLs never carry secrets in this tool, but keep the hook for logging."""
    return url


def urllib_transport(url: str, headers: Mapping[str, str], timeout: float) -> Response:
    if not url.startswith("https://"):
        msg = "only https URLs are allowed"
        raise HttpError(url, None, msg)
    req = urllib.request.Request(url, headers=dict(headers))  # noqa: S310 (https enforced)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            return Response(resp.status, resp.read())
    except urllib.error.HTTPError as e:
        return Response(e.code, e.read() or b"")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise HttpError(url, None, f"network error: {e}") from e


def build_url(base: str, params: Mapping[str, str | int]) -> str:
    return base + "?" + urllib.parse.urlencode({k: str(v) for k, v in params.items()})


@dataclass
class RateLimiter:
    """Enforces a minimum interval between requests to the same host."""

    intervals: Mapping[str, float]
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    _last: dict[str, float] = field(default_factory=dict)

    def wait(self, host: str) -> None:
        interval = self.intervals.get(host, 0.0)
        last = self._last.get(host)
        if last is not None and interval > 0:
            remaining = interval - (self.clock() - last)
            if remaining > 0:
                self.sleep(remaining)
        self._last[host] = self.clock()


@dataclass
class HttpFetcher:
    """GET JSON with rate limiting, retry with exponential backoff and caching."""

    limiter: RateLimiter
    cache: Cache | None = None
    transport: Transport = urllib_transport
    sleep: Callable[[float], None] = time.sleep
    max_retries: int = 3
    backoff_base: float = 2.0
    timeout: float = 15.0
    refresh: bool = False

    def get_json(
        self, url: str, headers: Mapping[str, str] | None = None, *, cache: bool = True
    ) -> object:
        use_cache = cache and self.cache is not None
        if use_cache and not self.refresh and self.cache is not None:
            hit = self.cache.get(url)
            if hit is not None:
                return Response(200, hit).json()
        resp = self._get_with_retry(url, {"User-Agent": USER_AGENT, **(headers or {})})
        data = resp.json()  # validate before caching
        if use_cache and self.cache is not None:
            self.cache.put(url, resp.body)
        return data

    def _get_with_retry(self, url: str, headers: Mapping[str, str]) -> Response:
        host = urllib.parse.urlsplit(url).hostname or ""
        attempt = 0
        while True:
            self.limiter.wait(host)
            resp = self.transport(url, headers, self.timeout)
            if resp.status == 200:
                return resp
            if resp.status in RETRY_STATUSES and attempt < self.max_retries:
                self.sleep(self.backoff_base * (2**attempt))
                attempt += 1
                continue
            raise HttpError(url, resp.status, "HTTP error")
