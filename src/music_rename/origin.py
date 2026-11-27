"""Guess whether an artist is Japanese (MusicBrainz country + Apple genre)."""

from __future__ import annotations

import tomllib
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import resources
from typing import Literal, cast

from music_rename.http import Fetcher, HttpError, build_url
from music_rename.models import OriginResult

MUSICBRAINZ_URL = "https://musicbrainz.org/ws/2/artist"
MIN_SCORE = 90

MbCountry = Literal["jp", "foreign", "none", "error"]


def load_default_jp_genres() -> frozenset[str]:
    text = resources.files("music_rename.data").joinpath("jp_genres.toml").read_text("utf-8")
    data = tomllib.loads(text)
    genres = data.get("genres", [])
    return frozenset(str(g) for g in genres if isinstance(g, str))


def _norm(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _key(value: str) -> str:
    """Comparison key: NFKC, casefold, no spaces or middle dots."""
    return "".join(ch for ch in _norm(value) if not ch.isspace() and ch not in "・･")


def _names(artist: dict[str, object]) -> set[str]:
    names = {artist.get("name"), artist.get("sort-name")}
    aliases = artist.get("aliases")
    if isinstance(aliases, list):
        names |= {a.get("name") for a in aliases if isinstance(a, dict)}
    return {_key(n) for n in names if isinstance(n, str)}


def _escape_lucene(value: str) -> str:
    special = '+-&|!(){}[]^"~*?:\\/'
    return "".join("\\" + ch if ch in special else ch for ch in value)


@dataclass(frozen=True)
class MbLookup:
    country: MbCountry
    detail: str


@dataclass
class MusicBrainzClient:
    fetcher: Fetcher

    def query_url(self, name: str) -> str:
        q = _escape_lucene(name)
        return build_url(
            MUSICBRAINZ_URL,
            {"query": f'artist:"{q}" OR alias:"{q}"', "fmt": "json", "limit": 3},
        )

    def lookup(self, name: str) -> MbLookup:
        try:
            data = self.fetcher.get_json(self.query_url(name))
        except (HttpError, ValueError) as e:
            return MbLookup("error", f"MusicBrainz unavailable: {e}")
        if not isinstance(data, dict):
            return MbLookup("error", "MusicBrainz: unexpected response")
        artists = data.get("artists")
        if not isinstance(artists, list):
            return MbLookup("error", "MusicBrainz: unexpected response")
        for a in artists:
            if not isinstance(a, dict):
                continue
            score = a.get("score")
            if not isinstance(score, int) or score < MIN_SCORE:
                continue
            if _key(name) not in _names(cast("dict[str, object]", a)):
                continue  # fuzzy hit (e.g. ガンナ -> 桐島カンナ): ignore
            country = a.get("country")
            area = a.get("area")
            area_name = area.get("name") if isinstance(area, dict) else None
            mb_name = a.get("name")
            label = f"MusicBrainz: {mb_name} ({country or area_name or '?'})"
            if country == "JP" or area_name == "Japan":
                return MbLookup("jp", label)
            if isinstance(country, str) and country:
                return MbLookup("foreign", label)
            if isinstance(area_name, str) and area_name:
                return MbLookup("foreign", label)
        return MbLookup("none", "MusicBrainz: no match")


@dataclass
class OriginJudge:
    musicbrainz: MusicBrainzClient | None
    jp_genres: frozenset[str]
    exclude: frozenset[str]

    @classmethod
    def create(
        cls,
        musicbrainz: MusicBrainzClient | None,
        extra_jp_genres: Iterable[str] = (),
        exclude: Iterable[str] = (),
    ) -> OriginJudge:
        genres = {_norm(g) for g in load_default_jp_genres()} | {_norm(g) for g in extra_jp_genres}
        return cls(musicbrainz, frozenset(genres), frozenset(_norm(e) for e in exclude))

    def is_jp_genre(self, genres: Iterable[str]) -> str | None:
        for g in genres:
            if g and _norm(g) in self.jp_genres:
                return g
        return None

    def judge(self, name: str, genres: Iterable[str]) -> OriginResult:
        if _norm(name) in self.exclude:
            return OriginResult("jp", "excluded by config")
        jp_genre = self.is_jp_genre(genres)
        genre_part = f"genre {jp_genre}" if jp_genre else "no Japanese genre"
        mb = (
            self.musicbrainz.lookup(name)
            if self.musicbrainz is not None
            else MbLookup("error", "MusicBrainz disabled")
        )
        if mb.country == "jp":
            return OriginResult("jp", mb.detail)
        if mb.country == "foreign":
            if jp_genre:
                return OriginResult("unknown", f"{mb.detail}, but {genre_part}")
            return OriginResult("foreign", mb.detail)
        # no match or error: genre only
        if jp_genre:
            return OriginResult("jp", f"{mb.detail}; {genre_part}")
        return OriginResult("foreign", f"{mb.detail}; {genre_part} (weak evidence)")
