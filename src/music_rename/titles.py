"""Song-title and album-title proposals for non-Japanese artists (design T1-T5)."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from music_rename.katakana import has_japanese_script, has_katakana
from music_rename.models import (
    TITLE_FIELDS,
    AlbumTitles,
    Field,
    OriginResult,
    Proposal,
    TitleProposal,
    TrackRef,
)
from music_rename.origin import OriginJudge
from music_rename.sources.base import SourceError, TitleSource
from music_rename.sources.itunes import exact_key

Progress = Callable[[str], None]
Step = Callable[[str, int, int, str], None]  # phase, index (from 1), total, name

# One Hepburn/Kunrei syllable, a syllabic n, or the first half of a doubled consonant.
_ROMAJI_WORD = re.compile(
    r"(?:(?:ky|gy|sh|sy|ch|ty|cy|zy|j|jy|ny|hy|by|py|my|ry|ts|[kgsztdnhbpmyrwfv])?[aeiou]"
    r"|n(?![aeiouy])|([kgsztdhbpmrfc])(?=\1))+"
)
_WORD = re.compile(r"[A-Za-z]+")
ROMAJI_MIN_LONG_WORD = 5  # at least one word this long must parse as romaji
ROMAJI_ARTIST_RATIO = 0.5  # this share of an artist's titles romanized -> artist is Japanese


def looks_romanized(text: str) -> bool:
    """True when every word reads as Japanese romaji ("Hanmen Kyoushi", "Madaikeruka?").

    English titles almost always contain a word that does not ("Rain Dogs", "Language").
    """
    words = [w.lower() for w in _WORD.findall(text) if len(w) > 1]
    if not words or not all(_ROMAJI_WORD.fullmatch(w) for w in words):
        return False
    return any(len(w) >= ROMAJI_MIN_LONG_WORD for w in words)


_BRACKETED = re.compile(r"[\(\[（【〔][^\)\]）】〕]*[\)\]）】〕]")


def only_bracketed_name_changes(original: str, proposed: str) -> bool:
    """True when the Japanese text sits only in brackets ("Skit (feat. 太華)" -> "(feat. Taika)").

    That is a Japanese collaborator's name being romanized, not a title translated,
    and a hint that the act itself may be Japanese.
    """
    outside = _BRACKETED.sub("", original)
    return not is_japanese(outside) and exact_key(outside) == exact_key(
        _BRACKETED.sub("", proposed)
    )


def is_japanese(value: str) -> bool:
    return has_katakana(value) or has_japanese_script(value)


def artist_after_apply(proposals: Iterable[Proposal]) -> dict[str, str]:
    """Current artist value -> value after apply, for artist rows marked apply."""
    return {
        p.entry.original: p.proposed
        for p in proposals
        if p.action == "apply" and p.proposed and "artist" in p.entry.fields
    }


def effective_artist(track: TrackRef, renames: Mapping[str, str]) -> str:
    return renames.get(track.artist, track.artist)


def title_targets(
    tracks: Iterable[TrackRef], renames: Mapping[str, str], fields: Sequence[Field]
) -> dict[str, list[TrackRef]]:
    """Tracks with a Japanese song/album title whose artist (after apply) is not Japanese."""
    wanted = [f for f in TITLE_FIELDS if f in fields]
    by_artist: dict[str, list[TrackRef]] = defaultdict(list)
    if not wanted:
        return {}
    for t in tracks:
        artist = effective_artist(t, renames)
        if not artist.strip() or is_japanese(artist):
            continue
        if any(is_japanese(t.get(f)) for f in wanted):
            by_artist[artist].append(t)
    return dict(sorted(by_artist.items()))


@dataclass
class _Acc:
    """Collects proposals keyed by (field, original); detects conflicting translations."""

    artist: str
    reason: str
    english: dict[tuple[Field, str], set[str]]
    albums: dict[tuple[Field, str], set[str]]
    count: dict[tuple[Field, str], int]
    urls: dict[tuple[Field, str], set[str]]

    def add(self, target: Field, original: str, proposed: str, album: str, url: str) -> None:
        key = (target, original)
        self.english.setdefault(key, set()).add(proposed)
        self.albums.setdefault(key, set()).add(album)
        self.count[key] = self.count.get(key, 0) + 1
        if url:
            self.urls.setdefault(key, set()).add(url)

    def romanized_share(self) -> float:
        names = [next(iter(v)) for v in self.english.values() if len(v) == 1]
        if not names:
            return 0.0
        return sum(looks_romanized(n) for n in names) / len(names)

    def proposals(self) -> list[TitleProposal]:
        out: list[TitleProposal] = []
        for (target, original), names in sorted(self.english.items()):
            key = (target, original)
            conflict = len(names) > 1
            english = next(iter(names))
            romaji = not conflict and looks_romanized(english)
            name_only = not conflict and only_bracketed_name_changes(original, english)
            notes: tuple[str, ...] = ()
            if conflict:
                notes = (f"different English titles: {' / '.join(sorted(names))}",)
            elif romaji:
                notes = ("looks like romanized Japanese; check before applying",)
            elif name_only:
                notes = ("only a Japanese name in brackets changes; check before applying",)
            doubtful = romaji or name_only
            out.append(
                TitleProposal(
                    target=target,
                    original=original,
                    proposed=None if conflict else next(iter(names)),
                    artist=self.artist,
                    albums=tuple(sorted(self.albums[key])),
                    track_count=self.count[key],
                    confidence="none" if conflict else "low" if doubtful else "high",
                    origin_reason=self.reason,
                    action="skip" if conflict or doubtful else "apply",
                    catalog_url=" ".join(sorted(self.urls.get(key, set()))),
                    notes=notes,
                )
            )
        return out


def _album_changes(
    acc: _Acc, tracks: Sequence[TrackRef], album: AlbumTitles, fields: Sequence[Field]
) -> int:
    """Add the changes one catalog album supports; returns how many tracks matched."""
    by_local = {exact_key(k): v for k, v in album.tracks.items()}
    matched = 0
    for t in tracks:
        if "name" in fields and is_japanese(t.name):
            english = by_local.get(exact_key(t.name))
            if english and not is_japanese(english) and english != t.name:
                acc.add("name", t.name, english, t.album, album.url)
                matched += 1
        if (
            "album" in fields
            and is_japanese(t.album)
            and album.english_album
            and not is_japanese(album.english_album)
            and album.english_album != t.album
        ):
            acc.add("album", t.album, album.english_album, t.album, album.url)
    return matched


@dataclass
class TitlePlanner:
    source: TitleSource
    judge: OriginJudge
    progress: Progress = lambda _msg: None
    on_step: Step = lambda _phase, _index, _total, _name: None

    def plan(
        self,
        tracks: Sequence[TrackRef],
        proposals: Sequence[Proposal],
        fields: Sequence[Field],
    ) -> list[TitleProposal]:
        targets = title_targets(tracks, artist_after_apply(proposals), fields)
        out: list[TitleProposal] = []
        total = len(targets)
        for i, (artist, artist_tracks) in enumerate(targets.items(), start=1):
            self.on_step("titles", i, total, artist)
            genres = {t.genre for t in artist_tracks if t.genre}
            origin: OriginResult = self.judge.confirmed_foreign(artist, genres)
            if origin.origin != "foreign":
                self.progress(f"[{i}/{total}] {artist}: skipped ({origin.reason})")
                continue
            acc = _Acc(artist, origin.reason, {}, {}, {}, {})
            countries = (origin.country,) if origin.country else ()
            by_album: dict[str, list[TrackRef]] = defaultdict(list)
            for t in artist_tracks:
                by_album[t.album].append(t)
            for album_name, album_tracks in sorted(by_album.items()):
                status = self._album(
                    acc, artist, album_name, album_tracks, fields, countries=countries
                )
                self.progress(f"[{i}/{total}] {artist} / {album_name or '(no album)'}: {status}")
            if acc.romanized_share() >= ROMAJI_ARTIST_RATIO:
                # A Japanese act sharing its name with a foreign one: its "English" titles
                # are romaji. Leave every title of this artist alone.
                self.progress(f"[{i}/{total}] {artist}: skipped (catalog titles are romanized)")
                continue
            out.extend(acc.proposals())
        return out

    def _album(
        self,
        acc: _Acc,
        artist: str,
        album_name: str,
        tracks: Sequence[TrackRef],
        fields: Sequence[Field],
        *,
        countries: Sequence[str] = (),
    ) -> str:
        if not album_name.strip():
            return "no album name"
        try:
            album = self.source.album_titles(artist, album_name, countries)
        except SourceError as e:
            return f"lookup failed: {e}"
        if album is None:
            return "album not found in the catalog"
        matched = _album_changes(acc, tracks, album, fields)
        return f"{matched} of {len(tracks)} title(s) found"
