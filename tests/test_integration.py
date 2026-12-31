"""End-to-end scenarios: CLI + pipeline with FakeLibrary and fake HTTP responses."""

from __future__ import annotations

import csv
import io
import time
import urllib.parse
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from music_rename.cli import main
from music_rename.config import Config
from music_rename.http import HttpError
from music_rename.models import Change
from music_rename.origin import MusicBrainzClient, OriginJudge
from music_rename.pipeline import Planner, Resolver, collect_entries
from music_rename.plan_csv import read_plan
from music_rename.sources.itunes import ITunesSource
from tests.fakes import FakeFetcher, FakeLibrary, track

ARTISTS = {
    # katakana: (english, id, genre, albums, mb_country)
    "マドンナ": ("Madonna", 20044, "Pop", ["Madonna"], None),
    "エルトン・ジョン": ("Elton John", 54657, "Pop", ["Diamonds"], None),
    "キキ・ディー": ("Kiki Dee", 1111, "Pop", ["Kiki"], None),
    "テレヴィジョン": ("Television", 14596532, "Rock", ["Television", "Marquee Moon"], None),
    "スピッツ": ("Spitz", 20, "J-Pop", ["ハチミツ"], "JP"),
    "ヨルシカ": ("Yorushika", 21, "Alternative", ["負け犬にアンコールはいらない"], "JP"),
    "ミノタウロス": ("Minotaur", 22, "Rock", ["Bull Run"], None),
    "ジョン・メイオール&ザ・ブルースブレイカーズ": (
        "John Mayall & The Bluesbreakers",
        23,
        "Blues",
        ["Blues Breakers"],
        "GB",
    ),
}


def library() -> FakeLibrary:
    return FakeLibrary(
        [
            track("T01", "マドンナ", "Madonna", name="Lucky Star", album="Madonna", genre="Pop"),
            track("T02", "エルトン・ジョン", "Elton John", album="Diamonds (Deluxe)", genre="Pop"),
            track(
                "T03", "エルトン・ジョン & キキ・ディー", "Elton John", album="Diamonds (Deluxe)"
            ),
            track("T04", "テレヴィジョン", "Television", album="Television", genre="Rock"),
            track(
                "T05", "スピッツ", "スピッツ", name="ロビンソン", album="ハチミツ", genre="J-Pop"
            ),
            track(
                "T06",
                "ヨルシカ",
                "ヨルシカ",
                album="負け犬にアンコールはいらない",
                genre="Alternative",
            ),
            track(
                "T07",
                "ジョン・メイオール&ザ・ブルースブレイカーズ",
                "Various Artists",
                album="Compilation",
                genre="Blues",
            ),
            track("T08", "ミノタウロス", "ミノタウロス", album="アルバムB", genre="Rock"),
            track("T09", "Madonna", "Madonna", album="Ray of Light"),
        ]
    )


def http(fail_itunes: bool = False) -> FakeFetcher:
    f = FakeFetcher(default={"resultCount": 0, "results": [], "artists": []})
    src = ITunesSource(f)
    mb = MusicBrainzClient(f)
    for kana, (en, aid, genre, albums, country) in ARTISTS.items():
        f.responses[src.search_url(kana)] = (
            HttpError("u", 500, "HTTP error")
            if fail_itunes
            else {"results": [{"artistName": en, "artistId": aid, "primaryGenreName": genre}]}
        )
        f.responses[src.lookup_url(str(aid))] = {
            "results": [
                {"wrapperType": "track", "collectionName": a, "trackName": "x"} for a in albums
            ]
        }
        f.responses[mb.query_url(kana)] = {
            "artists": ([{"name": kana, "score": 100, "country": country}] if country else [])
        }
        if country is None:  # listed under the English name only
            f.responses[mb.query_url(en)] = {
                "artists": [{"name": en, "score": 100, "country": "US"}]
            }
    return f


def factory(f: FakeFetcher) -> Callable[[Config, bool, Callable[[str], None]], Planner]:
    def make(cfg: Config, refresh: bool, progress: Callable[[str], None]) -> Planner:
        judge = OriginJudge.create(MusicBrainzClient(f), cfg.extra_jp_genres, cfg.exclude_artists)
        return Planner(Resolver(ITunesSource(f), cfg.matching, cfg.overrides), judge, progress)

    return make


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cfg = tmp_path / "config.toml"
    cfg.write_text(PATHS.format(tmp=tmp_path), encoding="utf-8")
    monkeypatch.setattr("music_rename.config.DEFAULT_CONFIG_PATH", cfg)
    return tmp_path


PATHS = 'backup_dir = "{tmp}/backups"\ncache_path = "{tmp}/cache.sqlite3"\n'


def write_config(env: Path, extra: str) -> None:
    (env / "config.toml").write_text(PATHS.format(tmp=env) + extra, encoding="utf-8")


def run(args: list[str], lib: FakeLibrary, f: FakeFetcher) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(
        args,
        library=lib,
        planner_factory=factory(f),
        out=out,
        err=err,
        now=lambda: datetime(2026, 11, 27, 12, 0, 0),
    )
    return code, out.getvalue(), err.getvalue()


def artists(lib: FakeLibrary) -> dict[str, tuple[str, str]]:
    return {t.persistent_id: (t.artist, t.album_artist) for t in lib.tracks}


def edit_csv(path: Path, original: str, action: str) -> None:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        if r["original"] == original:
            r["action"] = action
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def test_scenario1_review_flow(env: Path) -> None:
    lib, f = library(), http()
    plan = env / "plan.csv"
    code, out, _ = run(["plan", "-o", str(plan)], lib, f)
    assert code == 0
    assert "music-rename apply" in out
    rows = {r.original: r for r in read_plan(plan)}
    assert rows["マドンナ"].action == "apply"
    assert rows["スピッツ"].action == "skip"
    assert rows["ミノタウロス"].action == "skip"  # low confidence
    edit_csv(plan, "ジョン・メイオール&ザ・ブルースブレイカーズ", "apply")

    code, out, _ = run(["apply", str(plan)], lib, f)
    assert code == 0
    a = artists(lib)
    assert a["T01"] == ("Madonna", "Madonna")
    assert a["T02"][0] == "Elton John"
    assert a["T04"][0] == "Television"
    assert a["T07"][0] == "John Mayall & The Bluesbreakers"
    assert a["T05"] == ("スピッツ", "スピッツ")
    assert a["T06"] == ("ヨルシカ", "ヨルシカ")
    assert a["T08"][0] == "ミノタウロス"
    assert "Backup:" in out


def test_scenario2_no_review(env: Path) -> None:
    lib, f = library(), http()
    code, out, _ = run(["run", "--no-review", "-o", str(env / "rec.csv")], lib, f)
    assert code == 0
    a = artists(lib)
    assert a["T08"] == ("Minotaur", "Minotaur")  # low confidence applied when review is off
    assert a["T03"][0] == "Elton John & Kiki Dee"
    assert a["T05"] == ("スピッツ", "スピッツ")
    assert (env / "rec.csv").exists()
    assert list((env / "backups").glob("*.jsonl"))
    assert "low/medium confidence" in out


def test_run_with_review_on_only_plans(env: Path) -> None:  # X004
    lib, f = library(), http()
    before = artists(lib)
    code, out, _ = run(["run", "-o", str(env / "p.csv")], lib, f)
    assert code == 0
    assert artists(lib) == before
    assert "apply" in out


def test_no_review_from_config(env: Path) -> None:
    write_config(env, "review = false\n")
    lib, f = library(), http()
    run(["run", "-o", str(env / "p.csv")], lib, f)
    assert artists(lib)["T01"][0] == "Madonna"
    lib2 = library()
    run(["run", "--review", "-o", str(env / "p2.csv")], lib2, f)  # CLI wins
    assert artists(lib2)["T01"][0] == "マドンナ"


def test_dry_runs_change_nothing(env: Path) -> None:  # X003, X006
    lib, f = library(), http()
    before = artists(lib)
    _, out, _ = run(["run", "--no-review", "--dry-run", "-o", str(env / "p.csv")], lib, f)
    assert "[dry-run]" in out
    run(["apply", str(env / "p.csv"), "--dry-run"], lib, f)
    assert artists(lib) == before
    assert lib.write_calls == 0
    assert not (env / "backups").exists()


def test_scenario3_undo(env: Path) -> None:
    lib, f = library(), http()
    before = artists(lib)
    run(["run", "--no-review", "-o", str(env / "p.csv")], lib, f)
    backup = next((env / "backups").glob("*.jsonl"))
    _, out, _ = run(["undo", str(backup), "--dry-run"], lib, f)
    assert "[dry-run]" in out
    code, out, _ = run(["undo", str(backup)], lib, f)
    assert code == 0
    assert artists(lib) == before


def test_scenario4_interrupt_and_resume(env: Path) -> None:
    tracks = [track(f"P{i:03}", "マドンナ", album="Madonna") for i in range(450)]
    lib, f = FakeLibrary(tracks), http()
    run(["plan", "-o", str(env / "p.csv")], lib, f)
    edit_csv(env / "p.csv", "マドンナ", "apply")
    lib.interrupt_after_calls, lib.interrupt_after_items = 1, 0
    code, _, err = run(["apply", str(env / "p.csv")], lib, f)
    assert code == 130
    assert "resume" in err
    lib.interrupt_after_calls = None
    code, _, _ = run(["apply", str(env / "p.csv")], lib, f)
    assert code == 0
    assert all(t.artist == "Madonna" for t in lib.tracks)
    # undo across both backups restores everything
    for b in sorted((env / "backups").glob("*.jsonl"), reverse=True):
        run(["undo", str(b)], lib, f)
    assert all(t.artist == "マドンナ" for t in lib.tracks)


def test_scenario5_library_changed_after_plan(env: Path) -> None:
    lib, f = library(), http()
    run(["plan", "-o", str(env / "p.csv")], lib, f)
    lib.tracks.append(track("T10", "マドンナ"))
    lib.write([Change("T01", "artist", "マドンナ", "Madonna (US)")])
    run(["apply", str(env / "p.csv")], lib, f)
    a = artists(lib)
    assert a["T01"][0] == "Madonna (US)"
    assert a["T10"][0] == "Madonna"


def test_scenario6_api_down(env: Path) -> None:
    lib, f = library(), http(fail_itunes=True)
    before = artists(lib)
    code, _, _ = run(["plan", "-o", str(env / "p.csv")], lib, f)
    assert code == 0
    rows = read_plan(env / "p.csv")
    assert all(r.action == "skip" for r in rows)
    assert artists(lib) == before


def test_bad_csv_exit_code(env: Path) -> None:  # X007
    p = env / "bad.csv"
    p.write_text("action,original\n", encoding="utf-8")
    code, _, err = run(["apply", str(p)], library(), http())
    assert code == 1
    assert "missing column" in err


def test_bad_config_exit_code(env: Path) -> None:
    write_config(env, 'review = "yes"\n')
    code, _, err = run(["scan"], library(), http())
    assert code == 2
    assert "review" in err


def test_scan(env: Path) -> None:  # X001
    f = http()
    code, out, _ = run(["scan"], library(), f)
    assert code == 0
    assert "マドンナ" in out
    assert f.calls == []


def test_only_names_are_sent(env: Path) -> None:  # SEC003
    f = http()
    run(["plan", "-o", str(env / "p.csv")], library(), f)
    allowed = {"itunes.apple.com", "musicbrainz.org"}
    for url in f.calls:
        parts = urllib.parse.urlsplit(url)
        assert parts.hostname in allowed
        q = urllib.parse.parse_qs(parts.query)
        assert set(q) <= {"term", "country", "entity", "lang", "limit", "id", "query", "fmt"}
        assert "Lucky Star" not in url  # track titles never leave the machine


def test_throughput_50k_tracks() -> None:  # F001
    tracks = [track(f"P{i}", f"アーティスト{i % 2000}", album=f"A{i % 300}") for i in range(50_000)]
    t = time.perf_counter()
    entries = collect_entries(tracks, ("artist", "album_artist"))
    assert len(entries) == 2000
    assert time.perf_counter() - t < 5


def tom_waits_http() -> FakeFetcher:
    """トム・ウェイツ resolves to Tom Waits (US); Swordfishtrombones exists in jp and us stores."""
    f = FakeFetcher(default={"resultCount": 0, "results": [], "artists": []})
    src, mb = ITunesSource(f), MusicBrainzClient(f)
    f.responses[src.search_url("トム・ウェイツ")] = {
        "results": [{"artistName": "Tom Waits", "artistId": 1, "primaryGenreName": "Rock"}]
    }
    f.responses[src.lookup_url("1")] = {
        "results": [{"wrapperType": "track", "collectionName": "雨の犬", "trackName": "x"}]
    }
    f.responses[mb.query_url("Tom Waits")] = {
        "artists": [{"name": "Tom Waits", "score": 100, "country": "US"}]
    }
    f.responses[mb.query_url("日本のバンド")] = {
        "artists": [{"name": "日本のバンド", "score": 100, "country": "JP"}]
    }
    f.responses[src.album_search_url("Tom Waits", "雨の犬")] = {
        "results": [{"collectionId": 7, "collectionName": "雨の犬"}]
    }

    def album(country: str, name: str, artist: str, songs: list[str]) -> None:
        f.responses[src.album_lookup_url("7", country)] = {
            "results": [
                {"wrapperType": "collection", "collectionName": name, "artistName": artist},
                *[
                    {"wrapperType": "track", "trackId": i, "trackName": s}
                    for i, s in enumerate(songs)
                ],
            ]
        }

    album("jp", "雨の犬", "トム・ウェイツ", ["アンダーグラウンド", "地獄に落ちた男の歌", "Time"])
    album("us", "Rain Dogs", "Tom Waits", ["Underground", "Down, Down, Down", "Time"])
    return f


def test_scenario8_song_and_album_titles(env: Path) -> None:
    lib = FakeLibrary(
        [
            track(
                "W1", "トム・ウェイツ", "トム・ウェイツ", name="アンダーグラウンド", album="雨の犬"
            ),
            track(
                "W2", "トム・ウェイツ", "トム・ウェイツ", name="地獄に落ちた男の歌", album="雨の犬"
            ),
            track("W3", "トム・ウェイツ", "トム・ウェイツ", name="Time", album="雨の犬"),
            track("J1", "日本のバンド", "日本のバンド", name="アンダーグラウンド", album="地下"),
        ]
    )
    before = {t.persistent_id: t for t in lib.tracks}
    f = tom_waits_http()
    plan = env / "plan.csv"
    code, out, _ = run(["plan", "-o", str(plan)], lib, f)
    assert code == 0
    rows = {(r.fields, r.original, r.artist): r for r in read_plan(plan)}
    assert rows[(("name",), "アンダーグラウンド", "Tom Waits")].proposed == "Underground"
    assert rows[(("album",), "雨の犬", "Tom Waits")].proposed == "Rain Dogs"
    assert all(r.artist != "日本のバンド" for r in rows.values())

    code, out, _ = run(["apply", str(plan)], lib, f)
    assert code == 0
    t = {x.persistent_id: x for x in lib.tracks}
    assert (t["W1"].artist, t["W1"].name, t["W1"].album) == (
        "Tom Waits",
        "Underground",
        "Rain Dogs",
    )
    assert t["W2"].name == "Down, Down, Down"
    assert t["W3"].name == "Time"
    assert t["J1"] == before["J1"]  # same Japanese title, Japanese band: untouched

    backup = next(line for line in out.splitlines() if line.startswith("Backup: "))[8:]
    code, out, _ = run(["undo", backup], lib, f)
    assert code == 0
    assert {x.persistent_id: x for x in lib.tracks} == before
