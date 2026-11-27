"""Apple Music API (MusicKit) source. Optional: needs an Apple Developer Program key."""

from __future__ import annotations

import importlib
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, cast

from music_rename.config import MusicKitConfig
from music_rename.http import Fetcher, HttpError, build_url
from music_rename.models import Candidate, CatalogTitles
from music_rename.sources.base import SourceConfigError, SourceError

API_ROOT = "https://api.music.apple.com"
TOKEN_LIFETIME_SEC = 12 * 3600
TOKEN_REFRESH_MARGIN_SEC = 600
MAX_PAGES = 10


class _JwtModule(Protocol):
    def encode(
        self,
        payload: dict[str, object],
        key: str,
        algorithm: str,
        headers: dict[str, str],
    ) -> str: ...


def _load_jwt() -> _JwtModule:
    try:
        return cast("_JwtModule", importlib.import_module("jwt"))
    except ImportError as e:
        msg = "MusicKit support is not installed. Run: pip install 'music-rename[musickit]'"
        raise SourceConfigError(msg) from e


@dataclass
class DeveloperToken:
    """Creates and caches the ES256 developer token in memory only."""

    cfg: MusicKitConfig
    clock: Callable[[], float] = time.time
    _token: str = field(default="", repr=False)
    _expires: float = 0.0

    def get(self) -> str:
        now = self.clock()
        if self._token and now < self._expires - TOKEN_REFRESH_MARGIN_SEC:
            return self._token
        missing = self.cfg.missing()
        if missing:
            msg = (
                "MusicKit settings missing: "
                + ", ".join(missing)
                + " (set [musickit] in the config file or MUSIC_RENAME_MUSICKIT_* variables)"
            )
            raise SourceConfigError(msg)
        jwt = _load_jwt()
        try:
            key = Path(self.cfg.key_path).expanduser().read_text(encoding="utf-8")
        except OSError as e:
            msg = f"cannot read MusicKit key file {self.cfg.key_path}: {e.strerror}"
            raise SourceConfigError(msg) from e
        iat = int(now)
        try:
            token = jwt.encode(
                {"iss": self.cfg.team_id, "iat": iat, "exp": iat + TOKEN_LIFETIME_SEC},
                key,
                algorithm="ES256",
                headers={"kid": self.cfg.key_id},
            )
        except Exception as e:  # invalid key material; never include the key in the message
            msg = f"cannot sign MusicKit token with the given key ({type(e).__name__})"
            raise SourceConfigError(msg) from None
        self._token = token
        self._expires = iat + TOKEN_LIFETIME_SEC
        return token


def _dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value) if isinstance(value, dict) else {}


@dataclass
class MusicKitSource:
    fetcher: Fetcher
    token: DeveloperToken
    storefront: str = "jp"
    language: str = "en-US"
    limit: int = 5
    name: str = "musickit"

    def _get(self, url: str) -> dict[str, object]:
        headers = {"Authorization": "Bearer " + self.token.get()}
        try:
            data = self.fetcher.get_json(url, headers)
        except HttpError as e:
            if e.status in (401, 403):
                msg = "Apple Music API rejected the developer token; check key_id, team_id and key"
                raise SourceConfigError(msg) from e
            raise SourceError(str(e)) from e
        except ValueError as e:
            raise SourceError(str(e)) from e
        if not isinstance(data, dict):
            msg = "unexpected Apple Music API response"
            raise SourceError(msg)
        return cast("dict[str, object]", data)

    def search_url(self, katakana_name: str) -> str:
        return build_url(
            f"{API_ROOT}/v1/catalog/{self.storefront}/search",
            {"types": "artists", "term": katakana_name, "l": self.language, "limit": self.limit},
        )

    def albums_url(self, artist_id: str) -> str:
        return build_url(
            f"{API_ROOT}/v1/catalog/{self.storefront}/artists/{artist_id}/albums",
            {"l": self.language, "limit": 100},
        )

    def search_artist(self, katakana_name: str) -> list[Candidate]:
        data = self._get(self.search_url(katakana_name))
        artists = _dict(_dict(data.get("results")).get("artists"))
        items = artists.get("data")
        out: list[Candidate] = []
        for item in items if isinstance(items, list) else []:
            d = _dict(item)
            attrs = _dict(d.get("attributes"))
            name = attrs.get("name")
            artist_id = d.get("id")
            if not isinstance(name, str) or not isinstance(artist_id, str):
                continue
            genres = attrs.get("genreNames")
            genre = genres[0] if isinstance(genres, list) and genres else None
            url = attrs.get("url")
            out.append(
                Candidate(
                    name=name,
                    source_id=artist_id,
                    genre=genre if isinstance(genre, str) else None,
                    source="musickit",
                    url=url if isinstance(url, str) else "",
                )
            )
        return out

    def catalog_titles(self, candidate: Candidate) -> CatalogTitles:
        albums: set[str] = set()
        url: str | None = self.albums_url(candidate.source_id)
        pages = 0
        while url and pages < MAX_PAGES:
            data = self._get(url)
            items = data.get("data")
            for item in items if isinstance(items, list) else []:
                name = _dict(_dict(item).get("attributes")).get("name")
                if isinstance(name, str):
                    albums.add(name)
            nxt = data.get("next")
            if isinstance(nxt, str) and nxt:
                sep = "&" if "?" in nxt else "?"
                url = f"{API_ROOT}{nxt}{sep}l={self.language}"
            else:
                url = None
            pages += 1
        return CatalogTitles(frozenset(albums), frozenset())
