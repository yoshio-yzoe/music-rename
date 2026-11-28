"""Test doubles that honour the same contracts as the real implementations."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from music_rename.http import HttpError
from music_rename.models import Candidate, CatalogTitles, Change, TrackRef, WriteResult
from music_rename.sources.base import SourceError

FIXTURES = Path(__file__).parent / "fixtures"


def track(
    pid: str,
    artist: str,
    album_artist: str = "",
    *,
    name: str = "",
    album: str = "",
    genre: str = "",
) -> TrackRef:
    return TrackRef(pid, name or f"song-{pid}", album, artist, album_artist, genre)


@dataclass
class FakeLibrary:
    tracks: list[TrackRef]
    write_calls: int = 0
    interrupt_after_calls: int | None = None
    interrupt_after_items: int | None = None  # within the interrupted call

    def read_tracks(self) -> list[TrackRef]:
        return list(self.tracks)

    def write(self, changes: Sequence[Change]) -> list[WriteResult]:
        self.write_calls += 1
        results: list[WriteResult] = []
        index = {t.persistent_id: i for i, t in enumerate(self.tracks)}
        for n, c in enumerate(changes):
            if (
                self.interrupt_after_calls is not None
                and self.write_calls > self.interrupt_after_calls
                and n == (self.interrupt_after_items or 0)
            ):
                raise KeyboardInterrupt
            i = index.get(c.persistent_id)
            if i is None:
                results.append(WriteResult(c, "error", "track not found"))
                continue
            t = self.tracks[i]
            if t.get(c.field) != c.old:
                results.append(WriteResult(c, "conflict", f"current value: {t.get(c.field)}"))
                continue
            self.tracks[i] = (
                replace(t, artist=c.new) if c.field == "artist" else replace(t, album_artist=c.new)
            )
            results.append(WriteResult(c, "done"))
        return results

    def value(self, pid: str, field_name: str) -> str:
        t = next(t for t in self.tracks if t.persistent_id == pid)
        return t.artist if field_name == "artist" else t.album_artist


@dataclass
class FakeFetcher:
    """Maps URL -> JSON-able data, or an exception to raise."""

    responses: dict[str, object] = field(default_factory=dict)
    default: object = None
    calls: list[str] = field(default_factory=list)
    headers: list[Mapping[str, str]] = field(default_factory=list)

    def get_json(
        self, url: str, headers: Mapping[str, str] | None = None, *, cache: bool = True
    ) -> object:
        self.calls.append(url)
        self.headers.append(dict(headers or {}))
        value = self.responses.get(url, self.default)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise HttpError(url, 404, "not found in fake")
        return value


@dataclass
class FakeSource:
    """Name source driven by plain dicts."""

    artists: dict[str, list[Candidate]] = field(default_factory=dict)
    catalogs: dict[str, CatalogTitles] = field(default_factory=dict)
    fail_search: set[str] = field(default_factory=set)
    searches: list[str] = field(default_factory=list)
    name: str = "itunes"

    def search_artist(self, katakana_name: str) -> list[Candidate]:
        self.searches.append(katakana_name)
        if katakana_name in self.fail_search:
            msg = "boom"
            raise SourceError(msg)
        return self.artists.get(katakana_name, [])

    def catalog_titles(self, candidate: Candidate) -> CatalogTitles:
        return self.catalogs.get(candidate.source_id, CatalogTitles(frozenset(), frozenset()))


@dataclass
class FakeVerifyingSource(FakeSource):
    """FakeSource that also implements SongVerifier."""

    credits: dict[tuple[str, str], list[str] | Exception] = field(default_factory=dict)
    song_checks: list[tuple[str, str]] = field(default_factory=list)

    def credited_names(self, original: str, title: str) -> list[str]:
        self.song_checks.append((original, title))
        value = self.credits.get((original, title), [])
        if isinstance(value, Exception):
            raise value
        return value


def cand(name: str, sid: str, genre: str | None = "Pop") -> Candidate:
    return Candidate(name, sid, genre, "itunes", f"https://music.apple.com/jp/artist/{sid}")


def catalog(albums: Sequence[str] = (), titles: Sequence[str] = ()) -> CatalogTitles:
    return CatalogTitles(frozenset(albums), frozenset(titles))


def load_fixture(name: str) -> object:
    return json.loads((FIXTURES / "http" / name).read_text(encoding="utf-8"))
