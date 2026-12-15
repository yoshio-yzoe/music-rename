"""Song/album title proposals (v0.2): T001-T013, T101-T106, P301-P303, A301-A304, S011."""

from __future__ import annotations

import json
import subprocess
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from music_rename.backup import BackupLog, plan_undo, read_backup, write_with_backup
from music_rename.config import MatchingConfig
from music_rename.library import OsascriptLibrary
from music_rename.models import (
    ALL_FIELDS,
    ARTIST_FIELDS,
    Action,
    AlbumTitles,
    Change,
    Field,
    NameEntry,
    Proposal,
    TitleProposal,
    TrackRef,
)
from music_rename.origin import MusicBrainzClient, OriginJudge
from music_rename.pipeline import Planner, Resolver, apply_rows, build_changes, proposals_to_rows
from music_rename.plan_csv import PlanError, PlanRow, parse_plan, write_plan
from music_rename.sources.base import SourceError
from music_rename.sources.itunes import ITunesSource, same_artist
from music_rename.titles import TitlePlanner, looks_romanized, only_bracketed_name_changes
from tests.fakes import FakeFetcher, FakeLibrary, FakeSource, track

SWORD = "Swordfishtrombones (2023 Remaster)"
SWORD_JP = "ソードフィッシュトロンボーン (2023 Remaster)"


@dataclass
class FakeTitleSource(FakeSource):
    albums: dict[tuple[str, str], AlbumTitles | Exception] = field(default_factory=dict)
    album_calls: list[tuple[str, str]] = field(default_factory=list)
    album_countries: list[tuple[str, ...]] = field(default_factory=list)

    def album_titles(
        self, artist: str, album: str, countries: Sequence[str] = ()
    ) -> AlbumTitles | None:
        self.album_calls.append((artist, album))
        self.album_countries.append(tuple(countries))
        value = self.albums.get((artist, album))
        if isinstance(value, Exception):
            raise value
        return value


def judge(countries: dict[str, str | None], exclude: tuple[str, ...] = ()) -> OriginJudge:
    """MusicBrainz answers: name -> country code (None = no match)."""
    f = FakeFetcher(default={"artists": []})
    mb = MusicBrainzClient(f)
    for name, country in countries.items():
        hits = [{"name": name, "score": 100, "country": country}] if country else []
        f.responses[mb.query_url(name)] = {"artists": hits}
    return OriginJudge.create(mb, (), exclude)


def tw_album(**extra: str) -> AlbumTitles:
    tracks = {
        "アンダーグラウンド (2023 Remaster)": "Underground (2023 Remaster)",
        "地獄に落ちた男の歌 (2023 Remaster)": "Down, Down, Down (2023 Remaster)",
        "Shore Leave (2023 Remaster)": "Shore Leave (2023 Remaster)",
    }
    tracks.update(extra)
    return AlbumTitles(SWORD, SWORD, "Tom Waits", tracks, "https://music.apple.com/us/album/1")


def tw_tracks(artist: str = "Tom Waits", album: str = SWORD) -> list[TrackRef]:
    return [
        track("1", artist, artist, name="アンダーグラウンド (2023 Remaster)", album=album),
        track("2", artist, artist, name="地獄に落ちた男の歌 (2023 Remaster)", album=album),
        track("3", artist, artist, name="Shore Leave (2023 Remaster)", album=album),
    ]


def plan_titles(
    tracks: list[TrackRef],
    src: FakeTitleSource,
    j: OriginJudge,
    proposals: list[Proposal] | None = None,
    fields: tuple[Field, ...] = ALL_FIELDS,
) -> list[TitleProposal]:
    return TitlePlanner(src, j).plan(tracks, proposals or [], fields)


def by_original(props: list[TitleProposal]) -> dict[str, TitleProposal]:
    return {p.original: p for p in props}


# ------------------------------------------------------------------ planner


def test_song_titles() -> None:  # T001, T002, T004
    src = FakeTitleSource(albums={("Tom Waits", SWORD): tw_album()})
    props = by_original(plan_titles(tw_tracks(), src, judge({"Tom Waits": "US"})))
    under = props["アンダーグラウンド (2023 Remaster)"]
    assert (under.target, under.proposed, under.artist) == (
        "name",
        "Underground (2023 Remaster)",
        "Tom Waits",
    )
    assert (under.confidence, under.action) == ("high", "apply")
    assert (
        props["地獄に落ちた男の歌 (2023 Remaster)"].proposed == "Down, Down, Down (2023 Remaster)"
    )
    assert "Shore Leave (2023 Remaster)" not in props  # already English
    assert all(p.target == "name" for p in props.values())  # album name is English


def test_album_title() -> None:  # T003
    album = AlbumTitles(SWORD_JP, "Swordfishtrombones", "Tom Waits", {}, "")
    src = FakeTitleSource(albums={("Tom Waits", SWORD_JP): album})
    tracks = [track("1", "Tom Waits", name="Underground", album=SWORD_JP)]
    props = plan_titles(tracks, src, judge({"Tom Waits": "US"}))
    assert [(p.target, p.original, p.proposed) for p in props] == [
        ("album", SWORD_JP, "Swordfishtrombones")
    ]


@pytest.mark.parametrize(
    ("countries", "genre", "exclude"),
    [
        ({"RADWIMPS": "JP"}, "Rock", ()),  # T005
        ({}, "Rock", ()),  # T006 no MusicBrainz match
        ({"RADWIMPS": "US"}, "J-Pop", ()),  # T007
        ({"RADWIMPS": "US"}, "Rock", ("RADWIMPS",)),  # T009
    ],
)
def test_not_confirmed_foreign_is_skipped(
    countries: dict[str, str | None], genre: str, exclude: tuple[str, ...]
) -> None:
    src = FakeTitleSource()
    tracks = [track("1", "RADWIMPS", name="前前前世", album="君の名は。", genre=genre)]
    assert plan_titles(tracks, src, judge(countries, exclude)) == []
    assert src.album_calls == []  # no album lookups for these artists


def test_collaboration_origin() -> None:  # T008
    name = "Elton John & Kiki Dee"
    tracks = [track("1", name, name, name="恋のデュエット", album="X")]
    album = AlbumTitles("X", "X", name, {"恋のデュエット": "Don't Go Breaking My Heart"}, "")
    src = FakeTitleSource(albums={(name, "X"): album})
    ok = plan_titles(tracks, src, judge({"Elton John": "GB", "Kiki Dee": None}))
    assert [p.proposed for p in ok] == ["Don't Go Breaking My Heart"]
    vetoed = plan_titles(tracks, src, judge({"Elton John": "GB", "Kiki Dee": "JP"}))
    assert vetoed == []


def _artist_proposal(original: str, proposed: str, action: Action) -> Proposal:
    entry = NameEntry(
        original, frozenset(ARTIST_FIELDS), ("1",), frozenset(), frozenset(), frozenset()
    )
    return Proposal(entry, proposed, "high", "foreign", "", action, "itunes", "")


def test_uses_artist_name_after_apply() -> None:  # T010
    src = FakeTitleSource(albums={("Tom Waits", SWORD): tw_album()})
    tracks = tw_tracks(artist="トム・ウェイツ")
    renamed = [_artist_proposal("トム・ウェイツ", "Tom Waits", "apply")]
    props = plan_titles(tracks, src, judge({"Tom Waits": "US"}), renamed)
    assert {p.artist for p in props} == {"Tom Waits"}
    assert len(props) == 2


def test_skipped_artist_rename_means_no_titles() -> None:  # T011
    src = FakeTitleSource(albums={("Tom Waits", SWORD): tw_album()})
    skipped = [_artist_proposal("トム・ウェイツ", "Tom Waits", "skip")]
    props = plan_titles(
        tw_tracks(artist="トム・ウェイツ"), src, judge({"Tom Waits": "US"}), skipped
    )
    assert props == []


def test_titles_off_by_fields() -> None:  # T012
    src = FakeTitleSource(albums={("Tom Waits", SWORD): tw_album()})
    props = plan_titles(tw_tracks(), src, judge({"Tom Waits": "US"}), fields=ARTIST_FIELDS)
    assert props == []
    assert src.album_calls == []


def test_conflicting_translations() -> None:  # T013
    a = AlbumTitles("A", "A", "Tom Waits", {"雨": "Rain"}, "")
    b = AlbumTitles("B", "B", "Tom Waits", {"雨": "Rainbirds"}, "")
    src = FakeTitleSource(albums={("Tom Waits", "A"): a, ("Tom Waits", "B"): b})
    tracks = [
        track("1", "Tom Waits", name="雨", album="A"),
        track("2", "Tom Waits", name="雨", album="B"),
    ]
    (p,) = plan_titles(tracks, src, judge({"Tom Waits": "US"}))
    assert (p.proposed, p.action, p.confidence) == (None, "skip", "none")
    assert "Rain / Rainbirds" in p.notes[0]


def test_album_not_found_and_unmatched_and_failure() -> None:  # T101, T104, T106
    album = tw_album()
    src = FakeTitleSource(
        albums={
            ("Tom Waits", SWORD): album,
            ("Tom Waits", "Japan Only"): SourceError("boom"),
        }
    )
    tracks = [
        *tw_tracks(),
        track("4", "Tom Waits", name="知らない曲", album=SWORD),  # T104
        track("5", "Tom Waits", name="ベスト", album="Missing"),  # T101: album_titles -> None
        track("6", "Tom Waits", name="ベスト2", album="Japan Only"),  # T106
    ]
    messages: list[str] = []
    props = TitlePlanner(src, judge({"Tom Waits": "US"}), messages.append).plan(
        tracks, [], ALL_FIELDS
    )
    assert {p.original for p in props} == {
        "アンダーグラウンド (2023 Remaster)",
        "地獄に落ちた男の歌 (2023 Remaster)",
    }
    assert any("album not found" in m for m in messages)
    assert any("lookup failed: boom" in m for m in messages)


def test_english_side_still_japanese() -> None:  # T105
    album = AlbumTitles("A", "A", "Tom Waits", {"雨": "雨"}, "")
    src = FakeTitleSource(albums={("Tom Waits", "A"): album})
    assert (
        plan_titles(
            [track("1", "Tom Waits", name="雨", album="A")], src, judge({"Tom Waits": "US"})
        )
        == []
    )


def test_planner_without_title_source() -> None:
    planner = Planner(Resolver(FakeSource(), MatchingConfig()), judge({}))
    assert planner.plan_titles(tw_tracks(), [], ALL_FIELDS) == []


# ------------------------------------------------------------------ iTunes album_titles


def song(tid: int, name: str) -> dict[str, object]:
    return {"wrapperType": "track", "trackId": tid, "trackName": name}


def collection(cid: int, name: str, artist: str) -> dict[str, object]:
    return {
        "wrapperType": "collection",
        "collectionId": cid,
        "collectionName": name,
        "artistName": artist,
        "collectionViewUrl": f"https://music.apple.com/us/album/{cid}",
    }


def test_album_title_urls() -> None:  # S011
    src = ITunesSource(FakeFetcher())
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(src.album_search_url("Tom Waits", SWORD)).query)
    assert q["term"] == [f"{SWORD} Tom Waits"]
    assert q["entity"] == ["album"]
    assert q["country"] == ["jp"]
    lq = urllib.parse.parse_qs(urllib.parse.urlsplit(src.album_lookup_url("9", "us")).query)
    assert (lq["id"], lq["entity"], lq["country"], lq["limit"]) == (
        ["9"],
        ["song"],
        ["us"],
        ["200"],
    )


def test_itunes_album_titles() -> None:  # T001/T002 via iTunes, T102, T103
    f = FakeFetcher()
    src = ITunesSource(f)
    f.responses[src.album_search_url("Tom Waits", SWORD)] = {
        "results": [
            collection(1, "Swordfishtrombones", "トム・ウェイツ"),  # T102: not the remaster
            collection(2, SWORD, "トム・ウェイツ"),  # T103: US says another artist
            collection(3, SWORD, "トム・ウェイツ"),
        ]
    }
    f.responses[src.album_lookup_url("2", "us")] = {"results": [collection(2, SWORD, "Tom Wait")]}
    f.responses[src.album_lookup_url("3", "us")] = {
        "results": [
            collection(3, SWORD, "Tom Waits"),
            song(10, "Underground"),
            song(11, "Down, Down, Down"),
        ]
    }
    f.responses[src.album_lookup_url("3", "jp")] = {
        "results": [
            collection(3, SWORD, "トム・ウェイツ"),
            song(10, "アンダーグラウンド"),
            song(11, "地獄に落ちた男の歌"),
            song(12, "日本だけのボーナス"),
        ]
    }
    album = src.album_titles("Tom Waits", SWORD)
    assert album is not None
    assert album.tracks == {
        "アンダーグラウンド": "Underground",
        "地獄に落ちた男の歌": "Down, Down, Down",
    }
    assert (album.english_album, album.english_artist) == (SWORD, "Tom Waits")
    assert album.url.endswith("/3")
    assert src.album_lookup_url("1", "us") not in f.calls


def test_itunes_album_not_in_english_store() -> None:  # T101 via iTunes
    f = FakeFetcher()
    src = ITunesSource(f)
    f.responses[src.album_search_url("X", "A")] = {"results": [collection(1, "A", "エックス")]}
    f.responses[src.album_lookup_url("1", "us")] = {"resultCount": 0, "results": []}
    f.responses[src.song_search_url("X", "A")] = {"results": []}
    assert src.album_titles("X", "A") is None


def test_itunes_album_found_through_songs() -> None:  # T017
    """Album search shows "Porgy and Bess"; the tracks (and the library) say "ポーギーとベス"."""
    f = FakeFetcher()
    src = ITunesSource(f)
    artist, album = "Ella Fitzgerald & Louis Armstrong", "ポーギーとベス"
    f.responses[src.album_search_url(artist, album)] = {
        "results": [
            collection(5, "Porgy and Bess", "ルイ・アームストロング & エラ・フィッツジェラルド")
        ]
    }
    f.responses[src.song_search_url(artist, album)] = {
        "results": [
            {"collectionId": 5, "collectionName": album, "trackName": "序曲"},
            {"collectionId": 6, "collectionName": "Other", "trackName": "x"},
        ]
    }
    f.responses[src.album_lookup_url("5", "us")] = {
        "results": [
            collection(5, "Porgy and Bess", "Louis Armstrong & Ella Fitzgerald"),
            song(1, "Overture"),
        ]
    }
    f.responses[src.album_lookup_url("5", "jp")] = {
        "results": [collection(5, "Porgy and Bess", "ルイ・アームストロング"), song(1, "序曲")]
    }
    result = src.album_titles(artist, album)
    assert result is not None
    assert result.tracks == {"序曲": "Overture"}
    assert result.english_album == "Porgy and Bess"
    assert src.album_lookup_url("6", "us") not in f.calls


def test_itunes_album_from_home_store() -> None:  # T018
    """Not sold in the US: the artist's own country's store supplies the titles."""
    f = FakeFetcher()
    src = ITunesSource(f)
    f.responses[src.album_search_url("Jorge Ben Jor", "Força Bruta")] = {
        "results": [collection(7, "Força Bruta", "Jorge Ben Jor")]
    }
    f.responses[src.album_lookup_url("7", "us")] = {"resultCount": 0, "results": []}
    f.responses[src.album_lookup_url("7", "br")] = {
        "results": [collection(7, "Força Bruta", "Jorge Ben Jor"), song(1, "Zé Canjica")]
    }
    f.responses[src.album_lookup_url("7", "jp")] = {
        "results": [collection(7, "Força Bruta", "Jorge Ben Jor"), song(1, "ゼ・カンジカ")]
    }
    result = src.album_titles("Jorge Ben Jor", "Força Bruta", ["BR"])
    assert result is not None
    assert result.tracks == {"ゼ・カンジカ": "Zé Canjica"}
    assert result.url.endswith("/7")


@pytest.mark.parametrize(
    ("library", "catalog", "same"),
    [
        ("Tom Waits", "tom waits", True),
        ("Ella Fitzgerald & Louis Armstrong", "Louis Armstrong & Ella Fitzgerald", True),
        ("Ella Fitzgerald", "Louis Armstrong & Ella Fitzgerald", True),
        ("Tom Waits", "Tom Wait", False),
        ("Ella Fitzgerald & Count Basie", "Ella Fitzgerald", False),
    ],
)
def test_same_artist(library: str, catalog: str, same: bool) -> None:  # T019
    assert same_artist(library, catalog) is same


def test_planner_passes_home_country() -> None:  # T020
    src = FakeTitleSource(albums={("Tom Waits", SWORD): tw_album()})
    plan_titles(tw_tracks(), src, judge({"Tom Waits": "US"}))
    assert src.album_countries == [("US",)]


def test_itunes_album_failure() -> None:  # T106 via iTunes
    with pytest.raises(SourceError):
        ITunesSource(FakeFetcher()).album_titles("X", "A")


# ------------------------------------------------------------------ CSV


def test_csv_round_trip(tmp_path: Path) -> None:  # P301
    p = TitleProposal(
        "name", "アンダーグラウンド", "Underground", "Tom Waits", (SWORD,), 1, "high", "MB", "apply"
    )
    path = tmp_path / "plan.csv"
    write_plan(path, [], [p])
    (row,) = parse_plan(path.read_text(encoding="utf-8"))
    assert (row.fields, row.original, row.proposed, row.artist) == (
        ("name",),
        "アンダーグラウンド",
        "Underground",
        "Tom Waits",
    )
    assert row.is_title


def test_v01_csv_without_artist_column() -> None:  # P302
    (row,) = parse_plan(
        "action,original,proposed,fields\napply,マドンナ,Madonna,artist;album_artist\n"
    )
    assert (row.artist, row.is_title) == ("", False)


def test_title_row_needs_artist() -> None:  # P303
    with pytest.raises(PlanError) as e:
        parse_plan("action,original,proposed,fields,artist\napply,雨,Rain,name, \n")
    assert "line 2: artist is empty" in str(e.value)


def test_title_rows_are_unique_per_artist() -> None:
    text = (
        "action,original,proposed,fields,artist\n"
        "apply,雨,Rain,name,A\n"
        "apply,雨,Rain,name,B\n"
        "apply,雨,Rain,album,A\n"
        "apply,雨,Rain,name,A\n"
    )
    with pytest.raises(PlanError) as e:
        parse_plan(text)
    assert e.value.problems == ["line 5: duplicate row (also on line 2)"]


def test_mixed_fields_rejected() -> None:
    with pytest.raises(PlanError):
        parse_plan("action,original,proposed,fields,artist\napply,雨,Rain,artist;name,A\n")


# ------------------------------------------------------------------ apply / undo


def test_apply_only_touches_that_artist() -> None:  # A301
    tracks = [
        track("1", "Tom Waits", name="アンダーグラウンド"),
        track("2", "日本のバンド", name="アンダーグラウンド"),
    ]
    plan = [PlanRow(2, "apply", "アンダーグラウンド", "Underground", ("name",), "Tom Waits")]
    changes = build_changes(plan, tracks, ALL_FIELDS)
    assert [(c.persistent_id, c.field, c.new) for c in changes] == [("1", "name", "Underground")]


def test_artist_and_title_in_one_apply(tmp_path: Path) -> None:  # A302, A304
    lib = FakeLibrary(
        [track("1", "トム・ウェイツ", "トム・ウェイツ", name="アンダーグラウンド", album="雨の犬")]
    )
    plan = [
        PlanRow(2, "apply", "トム・ウェイツ", "Tom Waits", ARTIST_FIELDS),
        PlanRow(3, "apply", "アンダーグラウンド", "Underground", ("name",), "Tom Waits"),
        PlanRow(4, "apply", "雨の犬", "Rain Dogs", ("album",), "Tom Waits"),
    ]
    summary = apply_rows(lib, plan, ALL_FIELDS, tmp_path, dry_run=False)
    assert summary.count("done") == 4
    t = lib.tracks[0]
    assert (t.artist, t.album_artist, t.name, t.album) == (
        "Tom Waits",
        "Tom Waits",
        "Underground",
        "Rain Dogs",
    )

    assert summary.backup_path is not None
    contents = read_backup(summary.backup_path)
    current = {(t.persistent_id, f): t.get(f) for t in lib.tracks for f in ALL_FIELDS}
    undo = plan_undo(contents, current)
    write_with_backup(lib, BackupLog(tmp_path / "undo.jsonl"), undo.changes)
    t = lib.tracks[0]
    assert (t.artist, t.name, t.album) == ("トム・ウェイツ", "アンダーグラウンド", "雨の犬")


def test_title_rows_ignored_when_fields_exclude_them() -> None:
    plan = [PlanRow(2, "apply", "雨", "Rain", ("name",), "A")]
    assert build_changes(plan, [track("1", "A", name="雨")], ARTIST_FIELDS) == []


def test_proposals_to_rows_includes_titles() -> None:
    t = TitleProposal("album", "雨の犬", "Rain Dogs", "Tom Waits", (), 1, "high", "", "apply")
    (row,) = proposals_to_rows([], [t])
    assert (row.fields, row.artist, row.line) == (("album",), "Tom Waits", 2)


def test_osascript_payload_fields() -> None:  # A303, L201
    seen: list[list[dict[str, str]]] = []

    def runner(args: list[str]) -> subprocess.CompletedProcess[str]:
        seen.append(json.loads(Path(args[-1]).read_text(encoding="utf-8")))
        return subprocess.CompletedProcess(args, 0, '[{"status":"done"},{"status":"done"}]', "")

    OsascriptLibrary(runner).write([Change("1", "name", "a", "b"), Change("1", "album", "c", "d")])
    assert [c["field"] for c in seen[0]] == ["name", "album"]


# ------------------------------------------------------------------ guards found in acceptance


def test_alias_only_match_is_not_confirmed() -> None:  # T014: "MSC" -> My Secret Circus alias
    f = FakeFetcher(default={"artists": []})
    mb = MusicBrainzClient(f)
    f.responses[mb.query_url("MSC")] = {
        "artists": [
            {
                "name": "My Secret Circus",
                "score": 100,
                "area": {"name": "Melbourne"},
                "aliases": [{"name": "MSC"}],
            }
        ]
    }
    j = OriginJudge.create(mb)
    assert j.judge("MSC", ["Hip-Hop/Rap"]).origin == "foreign"  # artist names: aliases count
    assert j.confirmed_foreign("MSC", ["Hip-Hop/Rap"]).origin == "unknown"


@pytest.mark.parametrize(
    ("title", "romaji"),
    [
        ("Hanmen Kyoushi", True),
        ("Madaikeruka?", True),
        ("Mugon No Chikuseki", True),
        ("Shinjuku 2015", True),
        ("Underground", False),
        ("Rain Dogs", False),
        ("Time", False),  # short words alone do not count
        ("Over the Rainbow", False),
        ("Down, Down, Down", False),
    ],
)
def test_looks_romanized(title: str, romaji: bool) -> None:
    assert looks_romanized(title) is romaji


def test_romanized_row_is_skipped() -> None:  # T015
    album = AlbumTitles("A", "A", "X", {"東京": "Tokyo Station", "雨": "Rain", "夜": "Night"}, "")
    src = FakeTitleSource(albums={("X", "A"): album})
    tracks = [track(str(i), "X", name=n, album="A") for i, n in enumerate(["東京", "雨", "夜"])]
    props = by_original(plan_titles(tracks, src, judge({"X": "US"})))
    assert props["雨"].action == "apply"
    # "Tokyo Station" is not all romaji, so it stays; a pure-romaji title would be skipped
    album2 = AlbumTitles("A", "A", "X", {"東京": "Toukyou Eki", "雨": "Rain", "夜": "Night"}, "")
    src2 = FakeTitleSource(albums={("X", "A"): album2})
    props2 = by_original(plan_titles(tracks, src2, judge({"X": "US"})))
    assert (props2["東京"].action, props2["東京"].confidence) == ("skip", "low")
    assert "romanized" in props2["東京"].notes[0]
    assert props2["雨"].action == "apply"


def test_mostly_romanized_artist_is_dropped() -> None:  # T016: Japanese act with a foreign homonym
    titles = {"反面教師": "Hanmen Kyoushi", "支離滅裂": "Shiri Metsuretsu", "宇宙": "Space Pace"}
    src = FakeTitleSource(albums={("MSC", "A"): AlbumTitles("A", "A", "MSC", titles, "")})
    tracks = [track(str(i), "MSC", name=n, album="A") for i, n in enumerate(titles)]
    messages: list[str] = []
    props = TitlePlanner(src, judge({"MSC": "AU"}), messages.append).plan(tracks, [], ALL_FIELDS)
    assert props == []
    assert any("romanized" in m for m in messages)


@pytest.mark.parametrize(
    ("original", "proposed", "expected"),
    [
        ("Skit (feat. 太華)", "Skit (feat. Taika)", True),
        ("虹の彼方に", "Over the Rainbow", False),
        ("愛は火曜まで (Single Version)", "Love You Till Tuesday (Single Version)", False),
        ("Song (feat. 宇多田ヒカル) [Remix]", "Song (feat. Hikaru Utada) [Remix]", True),
    ],
)
def test_only_bracketed_name_changes(original: str, proposed: str, expected: bool) -> None:  # T021
    assert only_bracketed_name_changes(original, proposed) is expected


def test_bracketed_name_row_is_skipped() -> None:  # T021
    album = AlbumTitles(SWORD, SWORD, "Tom Waits", {"Skit (feat. 太華)": "Skit (feat. Taika)"}, "")
    src = FakeTitleSource(albums={("Tom Waits", SWORD): album})
    tracks = [track("1", "Tom Waits", "Tom Waits", name="Skit (feat. 太華)", album=SWORD)]
    (p,) = plan_titles(tracks, src, judge({"Tom Waits": "US"}))
    assert (p.action, p.confidence) == ("skip", "low")
    assert "brackets" in p.notes[0]
