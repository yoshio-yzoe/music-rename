"""Name source interface."""

from __future__ import annotations

from typing import Protocol

from music_rename.models import Candidate, CatalogTitles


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
