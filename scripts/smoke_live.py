"""Live smoke test against the real public APIs (not run in CI).

Checks that the iTunes Search API and MusicBrainz still answer in the shape this tool
expects. Usage: uv run python scripts/smoke_live.py
"""

from __future__ import annotations

import sys

from music_rename.http import HttpFetcher, RateLimiter
from music_rename.origin import MusicBrainzClient
from music_rename.sources.itunes import ITunesSource

EXPECTED = {"マドンナ": "Madonna", "テレヴィジョン": "Television"}


def main() -> int:
    fetcher = HttpFetcher(RateLimiter({"itunes.apple.com": 3.0, "musicbrainz.org": 1.1}))
    src = ITunesSource(fetcher)
    ok = True
    for kana, english in EXPECTED.items():
        cands = src.search_artist(kana)
        got = cands[0].name if cands else None
        titles = src.catalog_titles(cands[0]) if cands else None
        good = got == english and titles is not None and bool(titles.albums)
        ok &= good
        print(
            f"itunes {kana} -> {got} ({len(titles.albums) if titles else 0} albums)",
            "OK" if good else "NG",
        )
    mb = MusicBrainzClient(fetcher).lookup("スピッツ")
    ok &= mb.country == "jp"
    print(
        f"musicbrainz スピッツ -> {mb.country} ({mb.detail})", "OK" if mb.country == "jp" else "NG"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
