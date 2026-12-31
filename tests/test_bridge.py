"""The JSON protocol between the Mac app and the Python core."""

from __future__ import annotations

import io
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pytest

from music_rename.bridge import (
    PROTOCOL,
    AppRow,
    OfflineError,
    OfflineGuard,
    main,
    to_plan_rows,
)
from music_rename.config import Config, MatchingConfig
from music_rename.http import HttpError, Response
from music_rename.library import LibraryError
from music_rename.models import ALL_FIELDS, AlbumTitles, OriginResult, TrackRef
from music_rename.origin import OriginJudge
from music_rename.pipeline import Planner, Resolver, collect_entries, proposals_to_rows
from music_rename.titles import Step
from tests.fakes import FakeLibrary, FakeSource, cand, catalog, track

APP_FIXTURES = Path(__file__).parent.parent / "app" / "fixtures"
Message = dict[str, object]


class StubJudge(OriginJudge):
    """Japanese acts by name; everyone else is confirmed foreign."""

    def __init__(self) -> None:
        super().__init__(None, frozenset(), frozenset())

    def judge(self, name: str, genres: object, english: str | None = None) -> OriginResult:
        if name == "スピッツ":
            return OriginResult("jp", "MusicBrainz: スピッツ (JP)", code="jp_database")
        return OriginResult("foreign", "MusicBrainz", weak=name == "チプルソ")

    def confirmed_foreign(self, name: str, genres: object) -> OriginResult:
        return OriginResult("foreign", "MusicBrainz")


@dataclass
class TitledSource(FakeSource):
    albums: dict[tuple[str, str], AlbumTitles] = field(default_factory=dict)

    def album_titles(self, artist: str, album: str, countries: object = ()) -> AlbumTitles | None:
        return self.albums.get((artist, album))


def library() -> FakeLibrary:
    return FakeLibrary(
        [
            track(
                "T1",
                "テイラー・スウィフト",
                "テイラー・スウィフト",
                name="アワ・ソング",
                album="TS",
            ),
            track("T2", "Taylor Swift", "Taylor Swift", name="アワ・ソング", album="TS"),
            track("T3", "スピッツ", "スピッツ", name="ロビンソン", album="ハチミツ"),
            track("T4", "ミノタウロス", "", name="x", album="y"),
            track("T5", "デス", "デス", name="Zombie Ritual", album="Leprosy"),
            track("T6", "アイドル・はなこ", "", name="z", album="z"),
            track("T7", "ナゾノヒト", "", name="q", album="q"),
            track("T8", "チプルソ", "", name="r", album="Rap"),
        ]
    )


def source() -> TitledSource:
    return TitledSource(
        artists={
            "テイラー・スウィフト": [cand("Taylor Swift", "1")],
            "スピッツ": [cand("Spitz", "2")],
            "チプルソ": [cand("Tipleso", "5")],
            "ミノタウロス": [cand("Minotaur", "3"), cand("Minotaurus", "4")],
        },
        catalogs={"1": catalog(["TS"]), "2": catalog(["ハチミツ"]), "5": catalog(["Rap"])},
        fail_search={"デス"},
        albums={
            ("Taylor Swift", "TS"): AlbumTitles(
                "TS", "TS", "Taylor Swift", {"アワ・ソング": "Our Song"}, "https://example.com/ts"
            )
        },
    )


def planner_factory(cfg: Config, on_step: Step) -> Planner:
    return Planner(Resolver(source(), MatchingConfig()), StubJudge(), on_step=on_step)


@dataclass
class Session:
    library: FakeLibrary
    config: Path
    backups: Path
    clock: list[datetime] = field(default_factory=lambda: [datetime(2027, 1, 1, 12, 0, 0)])

    def run(self, *args: str, rows: object = None, raw: str | None = None) -> list[Message]:
        out = io.StringIO()
        text = raw if raw is not None else json.dumps({"rows": rows})
        self.code = main(
            ["--config", str(self.config), *args],
            library=self.library,
            planner_factory=planner_factory,
            stdin=io.StringIO(text),
            out=out,
            now=lambda: self.clock[0],
        )
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def plan(self, *args: str) -> list[Message]:
        return [m for m in self.run("plan", *args) if m["type"] == "row"]

    @property
    def files(self) -> list[Path]:
        return sorted(self.backups.glob("*.jsonl"))


@pytest.fixture
def session(tmp_path: Path) -> Session:
    config = tmp_path / "config.toml"
    backups = tmp_path / "backups"
    config.write_text(f'backup_dir = "{backups}"\ncache_path = "{tmp_path / "c.sqlite3"}"\n')
    return Session(library(), config, backups)


def row(rows: list[Message], original: str) -> Message:
    return next(r for r in rows if r["original"] == original)


def test_first_line_is_hello(session: Session) -> None:  # B1
    for args in (["plan"], ["history"], ["preview"], ["apply"], ["undo", "x"]):
        first = session.run(*args, rows=[])[0]
        assert first["type"] == "hello"
        assert first["protocol"] == PROTOCOL


def test_checked_equals_cli_action(session: Session) -> None:  # B2, B4
    rows = session.plan("--titles")
    p = planner_factory(Config(), lambda *_a: None)
    tracks = library().read_tracks()
    proposals = p.plan(collect_entries(tracks, ALL_FIELDS), review=True)
    expected = proposals_to_rows(proposals, p.plan_titles(tracks, proposals, ALL_FIELDS))
    assert [(r["original"], r["checked"]) for r in rows] == [
        (e.original, e.action == "apply") for e in expected
    ]
    assert session.library.write_calls == 0


@pytest.mark.parametrize(
    ("original", "group", "reason"),
    [
        ("テイラー・スウィフト", "ready", "matched"),
        ("スピッツ", "japanese", "jp_database"),
        ("アイドル・はなこ", "japanese", "jp_text"),
        ("ミノタウロス", "check", "weak_match"),
        ("チプルソ", "check", "maybe_japanese"),
        ("デス", "check", "lookup_failed"),
        ("ナゾノヒト", "check", "no_candidate"),
        ("アワ・ソング", "ready", "matched"),
    ],
)
def test_groups_and_reasons(session: Session, original: str, group: str, reason: str) -> None:  # B3
    r = row(session.plan("--titles"), original)
    assert (r["group"], r["reason"]) == (group, reason)


def test_plan_without_titles(session: Session) -> None:  # B5
    assert {r["kind"] for r in session.plan()} == {"artist"}


def test_preview_matches_apply(session: Session) -> None:  # B6, B7
    rows = session.plan("--titles")
    preview = session.run("preview", rows=rows)[-1]
    assert session.library.write_calls == 0
    assert session.files == []
    result = session.run("apply", rows=rows)[-1]
    assert (
        (preview["tracks"], preview["changes"]) == (result["tracks"], result["changes"]) == (2, 4)
    )
    assert session.library.value("T1", "artist") == "Taylor Swift"
    assert session.library.value("T1", "name") == "Our Song"
    assert session.library.value("T2", "name") == "Our Song"
    assert session.library.value("T3", "artist") == "スピッツ"
    assert [f.name for f in session.files] == [result["backup"]]


def test_titles_follow_an_unchecked_artist(session: Session) -> None:  # B8
    rows = session.plan("--titles")
    row(rows, "テイラー・スウィフト")["checked"] = False
    session.run("apply", rows=rows)
    assert session.library.value("T1", "artist") == "テイラー・スウィフト"
    assert session.library.value("T1", "name") == "Our Song"
    assert session.library.value("T2", "name") == "Our Song"


def test_titles_follow_an_edited_artist(session: Session) -> None:  # B9
    rows = session.plan("--titles")
    row(rows, "テイラー・スウィフト")["proposed"] = " TAYLOR SWIFT "
    session.run("apply", rows=rows)
    assert session.library.value("T1", "artist") == "TAYLOR SWIFT"
    assert session.library.value("T1", "name") == "Our Song"


def test_unchecked_title_is_left_alone(session: Session) -> None:
    rows = session.plan("--titles")
    row(rows, "アワ・ソング")["checked"] = False
    session.run("apply", rows=rows)
    assert session.library.value("T1", "name") == "アワ・ソング"


def test_title_rows_do_not_reach_other_artists() -> None:
    title = AppRow("曲", "Song", "", ("name",), "A", True)
    other = AppRow("ビー", "B", "B", ("artist",), "", True)
    assert [r.artist for r in to_plan_rows([other, title]) if r.is_title] == ["A"]


def test_bad_input_writes_nothing(session: Session) -> None:  # B10
    rows = session.plan()
    row(rows, "テイラー・スウィフト")["proposed"] = "  "
    bad = [
        session.run("apply", rows=rows),
        session.run("apply", raw="not json"),
        session.run("apply", raw="{}"),
        session.run("apply", rows=["x"]),
        session.run("apply", rows=[{**rows[0], "fields": ["genre"]}]),
        session.run("apply", rows=[{**rows[0], "checked": "yes"}]),
        session.run("apply", rows=[{**rows[0], "original": 1}]),
    ]
    assert [(m[-1]["type"], m[-1]["code"]) for m in bad] == [("error", "bad_request")] * len(bad)
    assert session.library.write_calls == 0


def test_undo_restores_everything(session: Session) -> None:  # B11, B13
    before = session.library.read_tracks()
    session.run("apply", rows=session.plan("--titles"))
    entry = session.run("history")[1]
    assert (entry["tracks"], entry["restorable"], entry["is_undo"]) == (2, 2, False)

    session.clock[0] = datetime(2099, 1, 2, 12, 0, 0)
    result = session.run("undo", str(entry["id"]))[-1]
    assert (result["type"], result["tracks"], result["failed"]) == ("result", 2, 0)
    assert session.library.read_tracks() == before

    newest, oldest = session.run("history")[1:3]
    assert newest["is_undo"] is True
    assert newest["date"] == "2099-01-02T12:00:00"
    assert (oldest["id"], oldest["restorable"]) == (entry["id"], 0)


def test_undo_keeps_later_edits(session: Session) -> None:  # B12
    backup = session.run("apply", rows=session.plan())[-1]["backup"]
    t = session.library.tracks[0]
    session.library.tracks[0] = TrackRef(
        t.persistent_id, t.name, t.album, "Mine", t.album_artist, t.genre
    )
    result = session.run("undo", str(backup))[-1]
    assert result["kept"] == 1
    assert session.library.value("T1", "artist") == "Mine"
    assert session.library.value("T1", "album_artist") == "テイラー・スウィフト"


def test_history_ignores_other_files(session: Session) -> None:
    session.backups.mkdir()
    (session.backups / "notes.json").write_text("{}")
    (session.backups / "empty.jsonl").write_text("")
    assert [m["type"] for m in session.run("history")] == ["hello", "done"]


@pytest.mark.parametrize("backup_id", ["../config.toml", "/etc/passwd", "missing.jsonl"])
def test_undo_rejects_unknown_ids(session: Session, backup_id: str) -> None:  # B14
    assert session.run("undo", backup_id)[-1]["code"] == "bad_request"


def test_library_errors_have_codes(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    def denied() -> list[TrackRef]:  # B15
        raise LibraryError("text for people", "permission_denied")

    monkeypatch.setattr(session.library, "read_tracks", denied)
    assert session.run("plan")[-1]["code"] == "permission_denied"


def test_offline_guard_stops_after_repeated_failures() -> None:  # B16
    ok = [False, False, True, False, False, False]

    def transport(url: str, headers: Mapping[str, str], timeout: float) -> Response:
        if ok.pop(0):
            return Response(503, b"")
        raise HttpError(url, None, "network error")

    guard = OfflineGuard(transport)
    for _ in range(2):
        with pytest.raises(HttpError):
            guard("https://x", {}, 1)
    assert guard("https://x", {}, 1).status == 503
    for _ in range(2):
        with pytest.raises(HttpError):
            guard("https://x", {}, 1)
    with pytest.raises(OfflineError):
        guard("https://x", {}, 1)


def test_interrupted_write_can_be_undone(session: Session) -> None:  # B17
    before = session.library.read_tracks()
    rows = session.plan("--titles")
    session.library.interrupt_after_calls = 0
    session.library.interrupt_after_items = 1
    assert session.run("apply", rows=rows)[-1]["code"] == "cancelled"
    assert session.library.read_tracks() != before
    session.library.interrupt_after_calls = None
    session.run("undo", session.files[0].name)
    assert session.library.read_tracks() == before


def test_samples_shared_with_the_app(session: Session) -> None:  # S1 (Python half)
    """app/fixtures is what the Swift tests decode. Rewrite with UPDATE_APP_FIXTURES=1."""
    plan = session.run("plan", "--titles")
    rows = [m for m in plan if m["type"] == "row"]
    preview = session.run("preview", rows=rows)
    apply = session.run("apply", rows=rows)
    apply[-1]["backup"] = "20270101-120000.jsonl"
    history = session.run("history")
    for m in history[1:-1]:
        m.update(id="20270101-120000.jsonl", date="2027-01-01T12:00:00")
    samples = {
        "plan": plan,
        "preview": preview,
        "apply": apply,
        "history": history,
        "error": session.run("undo", "missing.jsonl"),
    }
    for name, messages in samples.items():
        messages[0]["version"] = "0.0.0"
        text = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages)
        path = APP_FIXTURES / f"{name}.jsonl"
        if os.environ.get("UPDATE_APP_FIXTURES"):
            path.write_text(text, encoding="utf-8")
        assert path.read_text(encoding="utf-8") == text
