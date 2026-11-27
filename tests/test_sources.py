from __future__ import annotations

import importlib
import urllib.parse
from pathlib import Path

import pytest

from music_rename.config import MusicKitConfig
from music_rename.http import HttpError
from music_rename.sources.base import SourceConfigError, SourceError
from music_rename.sources.itunes import ITunesSource
from music_rename.sources.musickit import DeveloperToken, MusicKitSource
from tests.fakes import FakeFetcher, cand

SEARCH_MADONNA = {
    "resultCount": 2,
    "results": [
        {
            "wrapperType": "artist",
            "artistName": "Madonna",
            "artistId": 20044,
            "primaryGenreName": "Pop",
            "artistLinkUrl": "https://music.apple.com/jp/artist/madonna/20044",
        },
        {"wrapperType": "artist", "artistName": "日本マドンナ", "artistId": 380645052},
    ],
}
LOOKUP_ELTON = {
    "resultCount": 3,
    "results": [
        {"wrapperType": "artist", "artistName": "Elton John"},
        {"wrapperType": "track", "collectionName": "Diamonds", "trackName": "Your Song"},
        {"wrapperType": "track", "collectionName": "Rocketman", "trackName": "Rocket Man"},
    ],
}


def test_search_url() -> None:  # S001
    url = ITunesSource(FakeFetcher()).search_url("マドンナ")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert q["term"] == ["マドンナ"]
    assert q["country"] == ["jp"]
    assert q["lang"] == ["en_us"]
    assert q["entity"] == ["musicArtist"]
    assert "%E3%83%9E" in url


def test_search_parses_candidates() -> None:  # S002
    f = FakeFetcher()
    src = ITunesSource(f)
    f.responses[src.search_url("マドンナ")] = SEARCH_MADONNA
    cands = src.search_artist("マドンナ")
    assert cands[0].name == "Madonna"
    assert cands[0].source_id == "20044"
    assert cands[0].genre == "Pop"
    assert cands[0].source == "itunes"
    assert cands[1].genre is None


def test_lookup_skips_artist_row() -> None:  # S003
    f = FakeFetcher()
    src = ITunesSource(f)
    f.responses[src.lookup_url("54657")] = LOOKUP_ELTON
    t = src.catalog_titles(cand("Elton John", "54657"))
    assert t.albums == {"Diamonds", "Rocketman"}
    assert t.titles == {"Your Song", "Rocket Man"}


def test_empty_result() -> None:  # S004
    f = FakeFetcher(default={"resultCount": 0, "results": []})
    assert ITunesSource(f).search_artist("x") == []


def test_special_characters_kept() -> None:  # S005
    f = FakeFetcher(default={"results": [{"artistName": "Joey Bada$$", "artistId": 1}]})
    assert ITunesSource(f).search_artist("x")[0].name == "Joey Bada$$"


@pytest.mark.parametrize("bad", [[], {"results": "x"}, ValueError("invalid JSON")])
def test_bad_response_raises_source_error(bad: object) -> None:  # S101
    f = FakeFetcher(default=bad)
    with pytest.raises(SourceError):
        ITunesSource(f).search_artist("x")


def test_http_error_becomes_source_error() -> None:
    f = FakeFetcher(default=HttpError("u", 500, "HTTP error"))
    with pytest.raises(SourceError):
        ITunesSource(f).search_artist("x")


# ---------------------------------------------------------------- MusicKit


@pytest.fixture
def key_file(tmp_path: Path) -> Path:
    """A throwaway P-256 key generated per test run (no key material in the repo)."""
    ec = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ec")
    ser = pytest.importorskip("cryptography.hazmat.primitives.serialization")
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()).decode()
    p = tmp_path / "AuthKey_TEST.p8"
    p.write_text(pem)
    return p


def mk_cfg(key_file: Path) -> MusicKitConfig:
    return MusicKitConfig(key_path=str(key_file), key_id="KEYID12345", team_id="TEAMID1234")


def test_jwt_contents(key_file: Path) -> None:  # S009
    jwt = pytest.importorskip("jwt")
    tok = DeveloperToken(mk_cfg(key_file), clock=lambda: 1_000_000.0).get()
    header = jwt.get_unverified_header(tok)
    payload = jwt.decode(tok, options={"verify_signature": False})
    assert header["alg"] == "ES256"
    assert header["kid"] == "KEYID12345"
    assert payload == {"iss": "TEAMID1234", "iat": 1_000_000, "exp": 1_000_000 + 12 * 3600}


def test_token_is_regenerated_before_expiry(key_file: Path) -> None:  # SEC002
    pytest.importorskip("jwt")
    now = [1_000_000.0]
    t = DeveloperToken(mk_cfg(key_file), clock=lambda: now[0])
    first = t.get()
    now[0] += 60
    assert t.get() == first
    now[0] += 12 * 3600
    assert t.get() != first


def test_missing_settings() -> None:  # S102
    with pytest.raises(SourceConfigError, match="key_id"):
        DeveloperToken(MusicKitConfig(key_path="x", team_id="t")).get()


def test_bad_key_does_not_leak(tmp_path: Path) -> None:
    pytest.importorskip("jwt")
    p = tmp_path / "bad.p8"
    p.write_text("SECRET-MATERIAL")
    with pytest.raises(SourceConfigError) as ei:
        DeveloperToken(MusicKitConfig(str(p), "k", "t")).get()
    assert "SECRET-MATERIAL" not in str(ei.value)


def test_missing_extra(monkeypatch: pytest.MonkeyPatch, key_file: Path) -> None:  # S103
    real = importlib.import_module

    def fake_import(name: str, package: str | None = None) -> object:
        if name == "jwt":
            raise ImportError(name)
        return real(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    with pytest.raises(SourceConfigError, match=r"music-rename\[musickit\]"):
        DeveloperToken(mk_cfg(key_file)).get()


def test_musickit_search_and_header(key_file: Path) -> None:  # S007
    pytest.importorskip("jwt")
    f = FakeFetcher()
    src = MusicKitSource(f, DeveloperToken(mk_cfg(key_file)))
    url = src.search_url("マドンナ")
    assert "/v1/catalog/jp/search" in url
    assert "types=artists" in url
    assert "l=en-US" in url
    f.responses[url] = {
        "results": {
            "artists": {
                "data": [
                    {
                        "id": "20044",
                        "attributes": {
                            "name": "Madonna",
                            "genreNames": ["Pop"],
                            "url": "https://music.apple.com/jp/artist/20044",
                        },
                    }
                ]
            }
        }
    }
    c = src.search_artist("マドンナ")
    assert c[0].name == "Madonna"
    assert c[0].source == "musickit"
    assert f.headers[0]["Authorization"].startswith("Bearer ")


def test_musickit_paging(key_file: Path) -> None:  # S008
    pytest.importorskip("jwt")
    f = FakeFetcher()
    src = MusicKitSource(f, DeveloperToken(mk_cfg(key_file)))
    first = src.albums_url("1")
    f.responses[first] = {
        "data": [{"attributes": {"name": "A"}}],
        "next": "/v1/catalog/jp/artists/1/albums?offset=100",
    }
    f.responses["https://api.music.apple.com/v1/catalog/jp/artists/1/albums?offset=100&l=en-US"] = {
        "data": [{"attributes": {"name": "B"}}]
    }
    assert src.catalog_titles(cand("X", "1")).albums == {"A", "B"}


def test_musickit_401(key_file: Path) -> None:  # S104
    pytest.importorskip("jwt")
    f = FakeFetcher(default=HttpError("u", 401, "HTTP error"))
    src = MusicKitSource(f, DeveloperToken(mk_cfg(key_file)))
    with pytest.raises(SourceConfigError, match="rejected"):
        src.search_artist("x")
