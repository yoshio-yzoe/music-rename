"""iTunes Search API source (no authentication required)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from music_rename.http import Fetcher, HttpError, build_url
from music_rename.katakana import normalize, split_collab
from music_rename.matcher import normalize_title
from music_rename.models import AlbumTitles, Candidate, CatalogTitles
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


def exact_key(value: str) -> str:
    """Strict comparison key for album/artist/song names: brackets and suffixes are kept."""
    return " ".join(normalize(value).casefold().split())


def same_artist(library: str, catalog: str) -> bool:
    """The catalog credit names the library artist ("A & B" vs "B & A"; "A" on "A & B")."""
    if exact_key(library) == exact_key(catalog):
        return True
    want = {exact_key(n) for n in split_collab(library).names}
    have = {exact_key(n) for n in split_collab(catalog).names}
    return bool(want) and want <= have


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
    album_limit: int = 25
    album_track_limit: int = 200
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

    def album_search_url(self, artist: str, album: str) -> str:
        return build_url(
            SEARCH_URL,
            {
                "term": f"{album} {artist}",
                "country": self.country,
                "entity": "album",
                "limit": self.album_limit,
            },
        )

    def album_lookup_url(self, collection_id: str, country: str) -> str:
        return build_url(
            LOOKUP_URL,
            {
                "id": collection_id,
                "entity": "song",
                "country": country,
                "limit": self.album_track_limit,
            },
        )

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

    def _album(self, collection_id: str, country: str) -> tuple[dict[str, object], dict[str, str]]:
        """(collection record, trackId -> trackName) of one album in one storefront."""
        collection: dict[str, object] = {}
        tracks: dict[str, str] = {}
        for r in self._get(self.album_lookup_url(collection_id, country)):
            if r.get("wrapperType") == "collection":
                collection = r
            elif r.get("wrapperType") == "track":
                track_id = _str(r, "trackId")
                title = _str(r, "trackName")
                if track_id and title:
                    tracks[track_id] = title
        return collection, tracks

    def _album_ids(self, artist: str, album: str) -> Iterator[str]:
        """Catalog albums whose name equals ``album``, most likely first.

        The album search returns the collection's own (often English) name, while the
        library holds the name printed on its tracks ("Porgy and Bess" / "ポーギーとベス"),
        so songs are searched too (lazily: only when no album found so far fits).
        """
        want = exact_key(album)
        seen: set[str] = set()
        for url in (self.album_search_url(artist, album), self.song_search_url(artist, album)):
            for r in self._get(url):
                cid = _str(r, "collectionId")
                if cid and cid not in seen and exact_key(_str(r, "collectionName") or "") == want:
                    seen.add(cid)
                    yield cid

    def album_titles(
        self, artist: str, album: str, countries: Sequence[str] = ()
    ) -> AlbumTitles | None:
        stores = list(dict.fromkeys(c.lower() for c in (self.verify_country, *countries) if c))
        for collection_id in self._album_ids(artist, album):
            for store in stores:
                foreign, foreign_tracks = self._album(collection_id, store)
                if not foreign_tracks:
                    continue  # not sold in this storefront
                if not same_artist(artist, _str(foreign, "artistName") or ""):
                    break  # another artist's album of that name
                local, local_tracks = self._album(collection_id, self.country)
                titles = {
                    local_tracks[tid]: foreign_tracks[tid]
                    for tid in local_tracks.keys() & foreign_tracks.keys()
                }
                return AlbumTitles(
                    local_album=_str(local, "collectionName") or album,
                    english_album=_str(foreign, "collectionName") or "",
                    english_artist=_str(foreign, "artistName") or "",
                    tracks=titles,
                    url=_str(foreign, "collectionViewUrl") or "",
                )
        return None
