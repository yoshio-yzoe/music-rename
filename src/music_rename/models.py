"""Shared data types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Field = Literal["artist", "album_artist", "name", "album"]
ARTIST_FIELDS: tuple[Field, ...] = ("artist", "album_artist")
TITLE_FIELDS: tuple[Field, ...] = ("name", "album")
ALL_FIELDS: tuple[Field, ...] = (*ARTIST_FIELDS, *TITLE_FIELDS)

Origin = Literal["jp", "foreign", "unknown"]
Confidence = Literal["high", "medium", "low", "none"]
Action = Literal["apply", "skip"]
SourceName = Literal["itunes", "musickit", "dictionary"]
# Why an artist was judged Japanese ("" when not): lets a UI explain it without parsing text.
OriginCode = Literal["", "excluded", "jp_text", "jp_database", "jp_genre"]
LibraryErrorCode = Literal["music_not_running", "permission_denied", "other"]
WriteStatus = Literal["done", "conflict", "error"]

CONFIDENCE_ORDER: dict[Confidence, int] = {"none": 0, "low": 1, "medium": 2, "high": 3}


def min_confidence(values: list[Confidence]) -> Confidence:
    """Return the weakest confidence of the given values ("none" for an empty list)."""
    if not values:
        return "none"
    return min(values, key=lambda c: CONFIDENCE_ORDER[c])


@dataclass(frozen=True)
class TrackRef:
    """One track read from the Music library."""

    persistent_id: str
    name: str
    album: str
    artist: str
    album_artist: str
    genre: str

    def get(self, field_name: Field) -> str:
        value: str = getattr(self, field_name)
        return value


@dataclass(frozen=True)
class NameEntry:
    """A unique field value (one CSV row) and the library context it appears in."""

    original: str
    fields: frozenset[Field]
    track_ids: tuple[str, ...]
    albums: frozenset[str]
    titles: frozenset[str]
    genres: frozenset[str]


@dataclass(frozen=True)
class Candidate:
    """An English-name candidate returned by a name source."""

    name: str
    source_id: str
    genre: str | None
    source: SourceName
    url: str = ""


@dataclass(frozen=True)
class CatalogTitles:
    """Album and song titles of an artist in the catalog."""

    albums: frozenset[str]
    titles: frozenset[str]


@dataclass(frozen=True)
class AlbumTitles:
    """One catalog album seen from the local (jp) and the English storefront.

    ``tracks`` maps each local song title to the English title of the same track (trackId).
    """

    local_album: str
    english_album: str
    english_artist: str
    tracks: dict[str, str]
    url: str = ""


@dataclass(frozen=True)
class Resolution:
    """Result of resolving one (possibly partial) katakana name."""

    proposed: str | None
    confidence: Confidence
    candidate: Candidate | None
    note: str = ""
    failed: bool = False  # a lookup failed: "no candidate" may not be the real answer


@dataclass(frozen=True)
class OriginResult:
    origin: Origin
    reason: str
    country: str | None = None  # ISO code when known (e.g. "BR"): a store to look titles up in
    code: OriginCode = ""
    failed: bool = False  # the check itself failed, so nothing is known about the artist
    weak: bool = False  # "foreign" only because nothing pointed to Japan


@dataclass(frozen=True)
class Proposal:
    entry: NameEntry
    proposed: str | None
    confidence: Confidence
    origin: Origin
    origin_reason: str
    action: Action
    source: SourceName | None
    catalog_url: str
    notes: tuple[str, ...] = field(default_factory=tuple)
    origin_code: OriginCode = ""
    lookup_failed: bool = False
    weak_origin: bool = False


@dataclass(frozen=True)
class Change:
    """A single field write: only applied if the current value still equals ``old``."""

    persistent_id: str
    field: Field
    old: str
    new: str


@dataclass(frozen=True)
class WriteResult:
    change: Change
    status: WriteStatus
    message: str = ""


@dataclass(frozen=True)
class TitleProposal:
    """A song-title or album-title change, scoped to one artist (as it will be after apply)."""

    target: Field  # "name" or "album"
    original: str
    proposed: str | None
    artist: str
    albums: tuple[str, ...]
    track_count: int
    confidence: Confidence
    origin_reason: str
    action: Action
    catalog_url: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)
