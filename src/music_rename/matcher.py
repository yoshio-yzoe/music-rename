"""Confidence scoring: does a catalog artist own the works we have in the library?"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from music_rename.config import MatchingConfig
from music_rename.models import CatalogTitles, Confidence

_BRACKETED = re.compile(r"[\(\[（【〔][^\)\]）】〕]*[\)\]）】〕]")
_SUFFIX = re.compile(r"\s+-\s+(single|ep)\s*$", re.IGNORECASE)


def normalize_title(title: str) -> str:
    """Normalize an album/song title for comparison. May return an empty string."""
    s = unicodedata.normalize("NFKC", title).casefold()
    s = _SUFFIX.sub("", s)
    s = _BRACKETED.sub("", s)
    s = _SUFFIX.sub("", s)
    return "".join(ch for ch in s if ch.isalnum())


def normalized_set(titles: Iterable[str]) -> frozenset[str]:
    return frozenset(n for n in (normalize_title(t) for t in titles) if n)


@dataclass(frozen=True)
class MatchScore:
    confidence: Confidence
    album_hits: int
    title_hits: int


def score(
    library_albums: Iterable[str],
    library_titles: Iterable[str],
    catalog: CatalogTitles,
    cfg: MatchingConfig,
    *,
    only_candidate: bool,
) -> MatchScore:
    """Score one candidate.

    ``only_candidate`` is True when the search returned exactly one artist; it lets an
    entry with no albums of its own (compilation-only) reach "medium" instead of "low".
    """
    lib_albums = normalized_set(library_albums)
    lib_titles = normalized_set(library_titles)
    album_hits = len(lib_albums & normalized_set(catalog.albums))
    title_hits = len(lib_titles & normalized_set(catalog.titles))
    album_min = max(1, cfg.album_min)
    title_min = max(1, cfg.title_min)

    confidence: Confidence
    if album_hits >= album_min or title_hits >= title_min:
        confidence = "high"
    elif title_hits >= 1 or album_hits >= 1 or (not lib_albums and only_candidate):
        confidence = "medium"
    else:
        confidence = "low"
    return MatchScore(confidence, album_hits, title_hits)
