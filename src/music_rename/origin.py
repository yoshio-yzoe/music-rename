"""Guess whether an artist is Japanese (MusicBrainz country + Apple genre)."""

from __future__ import annotations

import tomllib
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import resources
from typing import Literal, cast

from music_rename.http import Fetcher, HttpError, build_url
from music_rename.katakana import split_collab
from music_rename.models import OriginResult

MUSICBRAINZ_URL = "https://musicbrainz.org/ws/2/artist"
MUSICBRAINZ_AREA_URL = "https://musicbrainz.org/ws/2/area"
MAX_AREA_HOPS = 5  # city -> prefecture/state -> country is usually 2-3 hops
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


def _names(artist: dict[str, object], *, aliases: bool = True) -> set[str]:
    names = {artist.get("name"), artist.get("sort-name")}
    alias_list = artist.get("aliases")
    if aliases and isinstance(alias_list, list):
        names |= {a.get("name") for a in alias_list if isinstance(a, dict)}
    return {_key(n) for n in names if isinstance(n, str)}


def _escape_lucene(value: str) -> str:
    special = '+-&|!(){}[]^"~*?:\\/'
    return "".join("\\" + ch if ch in special else ch for ch in value)


@dataclass(frozen=True)
class MbLookup:
    country: MbCountry
    detail: str
    code: str | None = None  # ISO country code of the matched artist


@dataclass
class MusicBrainzClient:
    fetcher: Fetcher

    def query_url(self, name: str) -> str:
        q = _escape_lucene(name)
        return build_url(
            MUSICBRAINZ_URL,
            {"query": f'artist:"{q}" OR alias:"{q}"', "fmt": "json", "limit": 3},
        )

    def area_url(self, area_id: str) -> str:
        return build_url(f"{MUSICBRAINZ_AREA_URL}/{area_id}", {"inc": "area-rels", "fmt": "json"})

    def area_country(self, area: dict[str, object]) -> str | None:
        """ISO country code of an area, walking "part of" parents (Shinjuku -> Tokyo -> Japan).

        Raises HttpError/ValueError when MusicBrainz cannot be reached.
        """
        current: object = area
        for _ in range(MAX_AREA_HOPS):
            if not isinstance(current, dict):
                return None
            if current.get("name") == "Japan":
                return "JP"
            codes = current.get("iso-3166-1-codes")
            if isinstance(codes, list) and codes and isinstance(codes[0], str):
                return codes[0]
            if current.get("type") == "Country":
                name = current.get("name")
                return name if isinstance(name, str) else None
            area_id = current.get("id")
            if not isinstance(area_id, str):
                return None
            data = self.fetcher.get_json(self.area_url(area_id))  # errors reach lookup()
            if not isinstance(data, dict):
                return None
            if data.get("type") == "Country" or data.get("iso-3166-1-codes"):
                current = data
                continue
            relations = data.get("relations")
            parents = [
                r.get("area")
                for r in (relations if isinstance(relations, list) else [])
                if isinstance(r, dict)
                and r.get("type") == "part of"
                and r.get("direction") == "backward"
            ]
            current = parents[0] if parents else None
        return None

    def _country(self, artist: dict[str, object]) -> str | None:
        country = artist.get("country")
        if isinstance(country, str) and country:
            return country
        area = artist.get("area")
        return (
            self.area_country(cast("dict[str, object]", area)) if isinstance(area, dict) else None
        )

    def lookup(self, name: str, *, strict: bool = False) -> MbLookup:
        """Country of the artist named ``name``.

        ``strict`` (song/album titles): primary names only (no aliases), and if any artist
        of that exact name is Japanese the answer is "jp" (MSC: Melbourne, Shinjuku, US).
        """
        try:
            data = self.fetcher.get_json(self.query_url(name))
        except (HttpError, ValueError) as e:
            return MbLookup("error", f"MusicBrainz unavailable: {e}")
        if not isinstance(data, dict):
            return MbLookup("error", "MusicBrainz: unexpected response")
        artists = data.get("artists")
        if not isinstance(artists, list):
            return MbLookup("error", "MusicBrainz: unexpected response")
        found: list[MbLookup] = []
        for a in artists:
            if not isinstance(a, dict):
                continue
            score = a.get("score")
            if not isinstance(score, int) or score < MIN_SCORE:
                continue
            artist = cast("dict[str, object]", a)
            if _key(name) not in _names(artist, aliases=not strict):
                continue  # fuzzy hit (e.g. ガンナ -> 桐島カンナ): ignore
            try:
                code = self._country(artist)
            except (HttpError, ValueError) as e:
                return MbLookup("error", f"MusicBrainz unavailable: {e}")
            if code is None:
                continue
            label = f"MusicBrainz: {artist.get('name')} ({code})"
            result = MbLookup("jp" if code == "JP" else "foreign", label, code)
            if not strict:
                return result
            found.append(result)
        if not found:
            return MbLookup("none", "MusicBrainz: no match")
        jp = [f for f in found if f.country == "jp"]
        return jp[0] if jp else found[0]  # any Japanese namesake vetoes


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

    def judge(self, name: str, genres: Iterable[str], english: str | None = None) -> OriginResult:
        """``english``: the catalog's name, asked when the katakana one gives no answer."""
        if _norm(name) in self.exclude:
            return OriginResult("jp", "excluded by config", code="excluded")
        jp_genre = self.is_jp_genre(genres)
        genre_part = f"genre {jp_genre}" if jp_genre else "no Japanese genre"
        mb = (
            self.musicbrainz.lookup(name)
            if self.musicbrainz is not None
            else MbLookup("error", "MusicBrainz disabled")
        )
        if (
            self.musicbrainz is not None
            and english
            and _key(english) != _key(name)
            and mb.country in ("none", "error")
        ):
            # Many foreign artists have no katakana alias, and MusicBrainz is often busy.
            # Strict: a Japanese act of that exact name wins over any namesake.
            second = self.musicbrainz.lookup(english, strict=True)
            if second.country != "none":
                mb = second
        if mb.country == "jp":
            return OriginResult("jp", mb.detail, code="jp_database")
        if mb.country == "foreign":
            if jp_genre:
                return OriginResult("unknown", f"{mb.detail}, but {genre_part}")
            return OriginResult("foreign", mb.detail)
        # no match or error: genre only
        if jp_genre:
            return OriginResult("jp", f"{mb.detail}; {genre_part}", code="jp_genre")
        if mb.country == "error" and self.musicbrainz is not None:
            # An outage says nothing about the artist: never read it as "not Japanese".
            return OriginResult("unknown", f"{mb.detail}; {genre_part}", failed=True)
        return OriginResult(
            "foreign",
            f"{mb.detail}; {genre_part} (weak evidence)",
            weak=self.musicbrainz is not None,  # without MusicBrainz, genre is all there is
        )

    def confirmed_foreign(self, name: str, genres: Iterable[str]) -> OriginResult:
        """Strict check used before renaming song/album titles.

        "foreign" only when MusicBrainz places the (lead) artist outside Japan and nothing
        points to Japan: no excluded name, no Japanese genre, no collaborator found in Japan.
        Anything less certain is "unknown", so Japanese titles of Japanese acts stay as they are.
        """
        if _norm(name) in self.exclude:
            return OriginResult("jp", "excluded by config", code="excluded")
        jp_genre = self.is_jp_genre(genres)
        if jp_genre:
            return OriginResult("jp", f"genre {jp_genre}", code="jp_genre")
        if self.musicbrainz is None:
            return OriginResult("unknown", "MusicBrainz disabled")
        # Primary names only: an alias match is how "MSC" (Japanese hip-hop) became
        # "My Secret Circus" (Melbourne).
        whole = self.musicbrainz.lookup(name, strict=True)
        if whole.country == "jp":
            return OriginResult("jp", whole.detail, code="jp_database")
        if whole.country == "foreign":
            return OriginResult("foreign", whole.detail, whole.code)
        split = split_collab(name)
        if not split.is_collab:
            return OriginResult("unknown", f"{whole.detail} (not confirmed as non-Japanese)")
        # "Elton John & Kiki Dee": the lead decides, any Japanese collaborator vetoes
        lookups = [
            self.musicbrainz.lookup(p.strip(), strict=True) for p in split.names if p.strip()
        ]
        jp = [m for m in lookups if m.country == "jp"]
        if jp:
            return OriginResult("jp", jp[0].detail, code="jp_database")
        if not lookups or lookups[0].country != "foreign":
            reason = lookups[0].detail if lookups else whole.detail
            return OriginResult("unknown", f"{reason} (not confirmed as non-Japanese)")
        return OriginResult("foreign", lookups[0].detail, lookups[0].code)
