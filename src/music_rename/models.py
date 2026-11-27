"""Shared data types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Field = Literal["artist", "album_artist"]
ALL_FIELDS: tuple[Field, ...] = ("artist", "album_artist")

Origin = Literal["jp", "foreign", "unknown"]
Confidence = Literal["high", "medium", "low", "none"]
Action = Literal["apply", "skip"]
SourceName = Literal["itunes", "musickit", "dictionary"]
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
        return self.artist if field_name == "artist" else self.album_artist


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
class Resolution:
    """Result of resolving one (possibly partial) katakana name."""

    proposed: str | None
    confidence: Confidence
    candidate: Candidate | None
    note: str = ""


@dataclass(frozen=True)
class OriginResult:
    origin: Origin
    reason: str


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
