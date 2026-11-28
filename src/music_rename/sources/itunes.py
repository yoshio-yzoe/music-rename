"""iTunes Search API source (no authentication required)."""

from __future__ import annotations

from dataclasses import dataclass

from music_rename.http import Fetcher, HttpError, build_url
from music_rename.katakana import normalize
from music_rename.matcher import normalize_title
from music_rename.models import Candidate, CatalogTitles
from music_rename.sources.base import SourceError

SEARCH_URL = "https://itunes.apple.com/search"
LOOKUP_URL = "https://itunes.apple.com/lookup"


def _records(data: object) -> list[dict[str, object]]:
    if not isinstance(data, dict):
        msg = "unexpected iTunes response"
        raise SourceError(msg)
    results = data.get("results")
    if not isinstance(results, list):
        msg = "unexpected iTunes response: no results"
        raise SourceError(msg)
    return [r for r in results if isinstance(r, dict)]


def _str(record: dict[str, object], key: str) -> str | None:
    value = record.get(key)
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


@dataclass
class ITunesSource:
    fetcher: Fetcher
    country: str = "jp"
    lang: str = "en_us"
    limit: int = 5
    verify_country: str = "us"
    song_limit: int = 25
    max_verify_tracks: int = 10
    name: str = "itunes"

    def search_url(self, katakana_name: str) -> str:
        return build_url(
            SEARCH_URL,
            {
                "term": katakana_name,
                "country": self.country,
                "entity": "musicArtist",
                "lang": self.lang,
                "limit": self.limit,
            },
        )

    def lookup_url(self, artist_id: str) -> str:
        return build_url(
            LOOKUP_URL,
            {
                "id": artist_id,
                "entity": "song",
                "country": self.country,
                "lang": self.lang,
                "limit": 200,
            },
        )

    def song_search_url(self, original: str, title: str) -> str:
        return build_url(
            SEARCH_URL,
            {
                "term": f"{title} {original}",
                "country": self.country,
                "entity": "song",
                "limit": self.song_limit,
            },
        )

    def track_lookup_url(self, track_ids: list[str]) -> str:
        return build_url(LOOKUP_URL, {"id": ",".join(track_ids), "country": self.verify_country})

    def _get(self, url: str) -> list[dict[str, object]]:
        try:
            return _records(self.fetcher.get_json(url))
        except (HttpError, ValueError) as e:
            raise SourceError(str(e)) from e

    def search_artist(self, katakana_name: str) -> list[Candidate]:
        out: list[Candidate] = []
        for r in self._get(self.search_url(katakana_name)):
            name = _str(r, "artistName")
            artist_id = _str(r, "artistId")
            if not name or not artist_id:
                continue
            out.append(
                Candidate(
                    name=name,
                    source_id=artist_id,
                    genre=_str(r, "primaryGenreName"),
                    source="itunes",
                    url=_str(r, "artistLinkUrl") or "",
                )
            )
        return out

    def catalog_titles(self, candidate: Candidate) -> CatalogTitles:
        albums: set[str] = set()
        titles: set[str] = set()
        for r in self._get(self.lookup_url(candidate.source_id)):
            if r.get("wrapperType") != "track":
                continue
            album = _str(r, "collectionName")
            title = _str(r, "trackName")
            if album:
                albums.add(album)
            if title:
                titles.add(title)
        return CatalogTitles(frozenset(albums), frozenset(titles))

    def credited_names(self, original: str, title: str) -> list[str]:
        want_title = normalize_title(title)
        want_artist = normalize(original).casefold()
        if not want_title:
            return []
        track_ids: list[str] = []
        for r in self._get(self.song_search_url(original, title)):
            track_id = _str(r, "trackId")
            if (
                track_id
                and track_id not in track_ids
                and normalize_title(_str(r, "trackName") or "") == want_title
                and normalize(_str(r, "artistName") or "").casefold() == want_artist
            ):
                track_ids.append(track_id)
        if not track_ids:
            return []
        names: list[str] = []
        for r in self._get(self.track_lookup_url(track_ids[: self.max_verify_tracks])):
            name = _str(r, "artistName")
            if name and name not in names:
                names.append(name)
        return names
