"""Name source interface."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from music_rename.models import AlbumTitles, Candidate, CatalogTitles


class SourceError(Exception):
    """A name source failed for one name (network, HTTP or parse error)."""


class SourceConfigError(Exception):
    """A name source cannot be used at all (missing settings, missing extra, bad key)."""


class NameSource(Protocol):
    name: str

    def search_artist(self, katakana_name: str) -> list[Candidate]:
        """Candidates for a katakana artist name, best first."""
        ...

    def catalog_titles(self, candidate: Candidate) -> CatalogTitles:
        """Album and song titles of the candidate artist in the catalog."""
        ...


@runtime_checkable
class SongVerifier(Protocol):
    """Optional capability: confirm a proposal through a song the library actually has."""

    def credited_names(self, original: str, title: str) -> list[str]:
        """English artist credits of catalog songs titled ``title`` credited to ``original``.

        Only songs whose title and local (katakana) credit both match the library are used.
        An empty list means "not found"; failures raise :class:`SourceError`.
        """
        ...


@runtime_checkable
class TitleSource(Protocol):
    """Optional capability: English song/album titles of a catalog album."""

    def album_titles(
        self, artist: str, album: str, countries: Sequence[str] = ()
    ) -> AlbumTitles | None:
        """The catalog album named ``album`` by ``artist`` (English name), or None.

        ``countries``: extra storefronts (e.g. the artist's home country) to read the
        titles from when the album is not sold in the default English storefront.

        Raises :class:`SourceError` on network or parse failures.
        """
        ...
