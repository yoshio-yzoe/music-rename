from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from pathlib import Path

import pytest

from music_rename.cache import Cache
from music_rename.config import (
    CliOverrides,
    Config,
    ConfigError,
    apply_cli,
    config_from_mapping,
    load_config,
)
from music_rename.http import (
    USER_AGENT,
    HttpError,
    HttpFetcher,
    RateLimiter,
    Response,
    urllib_transport,
)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s


class Transport:
    def __init__(self, statuses: list[int], body: bytes = b'{"ok": 1}') -> None:
        self.statuses = statuses
        self.body = body
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: Mapping[str, str], timeout: float) -> Response:
        self.calls.append((url, dict(headers)))
        status = self.statuses.pop(0) if self.statuses else 200
        return Response(status, self.body)


def fetcher(statuses: list[int], clock: Clock, cache: Cache | None = None) -> HttpFetcher:
    limiter = RateLimiter({"itunes.apple.com": 3.0}, clock=clock, sleep=clock.sleep)
    return HttpFetcher(limiter, cache, transport=Transport(statuses), sleep=clock.sleep)


def test_rate_limit_per_host() -> None:  # H001, H002
    clock = Clock()
    f = fetcher([], clock)
    for _ in range(3):
        f.get_json("https://itunes.apple.com/search?a=1", cache=False)
    assert clock.sleeps == [3.0, 3.0]
    f.get_json("https://musicbrainz.org/ws/2/artist?q", cache=False)
    assert clock.sleeps == [3.0, 3.0]


def test_backoff_on_429() -> None:  # H003
    clock = Clock()
    f = fetcher([429, 429, 200], clock)
    assert f.get_json("https://musicbrainz.org/x", cache=False) == {"ok": 1}
    assert clock.sleeps == [2.0, 4.0]


def test_retry_limit() -> None:  # H004
    clock = Clock()
    f = fetcher([500, 500, 500, 500, 200], clock)
    with pytest.raises(HttpError) as ei:
        f.get_json("https://musicbrainz.org/x", cache=False)
    assert ei.value.status == 500
    assert len(clock.sleeps) == 3


def test_non_retryable_status() -> None:
    f = fetcher([404], Clock())
    with pytest.raises(HttpError):
        f.get_json("https://musicbrainz.org/x", cache=False)


def test_user_agent_has_no_email() -> None:  # H005
    clock = Clock()
    f = fetcher([], clock)
    f.get_json("https://musicbrainz.org/x", cache=False)
    assert isinstance(f.transport, Transport)
    ua = f.transport.calls[0][1]["User-Agent"]
    assert ua == USER_AGENT
    assert ua.startswith("music-rename/")
    assert "@" not in ua


def test_cache_hit_avoids_network(tmp_path: Path) -> None:  # S006
    clock = Clock()
    f = fetcher([], clock, Cache(tmp_path / "c.sqlite3"))
    f.get_json("https://itunes.apple.com/a")
    f.get_json("https://itunes.apple.com/a")
    assert isinstance(f.transport, Transport)
    assert len(f.transport.calls) == 1


def test_invalid_json_not_cached(tmp_path: Path) -> None:
    cache = Cache(tmp_path / "c.sqlite3")
    f = HttpFetcher(RateLimiter({}), cache, transport=Transport([], body=b"<html>"))
    with pytest.raises(ValueError, match="invalid JSON"):
        f.get_json("https://itunes.apple.com/a")
    assert cache.get("https://itunes.apple.com/a") is None


def test_cache_ttl(tmp_path: Path) -> None:  # C001
    now = [0.0]
    c = Cache(tmp_path / "c.sqlite3", ttl_days=30, clock=lambda: now[0])
    c.put("k", b"v")
    now[0] = 29 * 86400
    assert c.get("k") == b"v"
    now[0] = 31 * 86400
    assert c.get("k") is None


def test_refresh_ignores_cache(tmp_path: Path) -> None:  # C002
    clock = Clock()
    cache = Cache(tmp_path / "c.sqlite3")
    cache.put("https://itunes.apple.com/a", b'{"old": 1}')
    f = fetcher([], clock, cache)
    f.refresh = True
    assert f.get_json("https://itunes.apple.com/a") == {"ok": 1}
    assert cache.get("https://itunes.apple.com/a") == b'{"ok": 1}'


def test_corrupt_cache_is_recreated(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "c.sqlite3"  # C003
    p.write_bytes(b"this is not sqlite" * 100)
    c = Cache(p)
    c.put("k", b"v")
    assert c.get("k") == b"v"
    assert "corrupt" in capsys.readouterr().err
    sqlite3.connect(p).close()


def test_https_only() -> None:
    with pytest.raises(HttpError, match="https"):
        urllib_transport("http://example.com", {}, 1)


# ---------------------------------------------------------------- config


def test_cli_overrides_file() -> None:  # G001
    cfg = apply_cli(config_from_mapping({"review": True}), CliOverrides(review=False))
    assert cfg.review is False


def test_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # G002
    monkeypatch.setattr("music_rename.config.DEFAULT_CONFIG_PATH", tmp_path / "missing.toml")
    cfg = load_config(None, env={})
    assert cfg == Config()
    assert cfg.review is True
    assert cfg.fields == ("artist", "album_artist", "name", "album")
    assert cfg.source == "itunes"


def test_invalid_values_reported_together() -> None:  # G003
    with pytest.raises(ConfigError) as ei:
        config_from_mapping({"review": "yes", "source": "spotify", "fields": ["title"]})
    text = " ".join(ei.value.problems)
    assert "review" in text
    assert "spotify" in text
    assert "title" in text


def test_full_file(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text(
        """
review = false
fields = ["artist"]
[rate_limit]
itunes_interval_sec = 5
[matching]
album_min = 2
verify_titles = 0
verify_country = "gb"
[origin]
extra_jp_genres = ["Visual Kei"]
[exclude]
artists = ["スピッツ"]
[overrides]
"ジョーイ・バッドアス" = "Joey Bada$$"
[musickit]
key_id = "FILEKEY"
""",
        encoding="utf-8",
    )
    cfg = load_config(p, env={"MUSIC_RENAME_MUSICKIT_KEY_ID": "ENVKEY"})
    assert cfg.review is False
    assert cfg.fields == ("artist",)
    assert cfg.rate_limit.itunes_interval_sec == 5.0
    assert cfg.matching.album_min == 2
    assert cfg.matching.verify_titles == 0
    assert cfg.matching.verify_country == "gb"
    assert cfg.extra_jp_genres == ("Visual Kei",)
    assert "スピッツ" in cfg.exclude_artists
    assert cfg.overrides["ジョーイ・バッドアス"] == "Joey Bada$$"
    assert cfg.musickit.key_id == "ENVKEY"


def test_musicbrainz_interval_cannot_go_below_one_second() -> None:
    with pytest.raises(ConfigError):
        config_from_mapping({"rate_limit": {"musicbrainz_interval_sec": 0.1}})


def test_missing_explicit_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml", env={})


def test_broken_toml(tmp_path: Path) -> None:
    p = tmp_path / "c.toml"
    p.write_text("review = = true")
    with pytest.raises(ConfigError):
        load_config(p, env={})


def test_verify_titles_must_be_non_negative() -> None:
    with pytest.raises(ConfigError) as e:
        config_from_mapping({"matching": {"verify_titles": -1}})
    assert "verify_titles" in str(e.value)
