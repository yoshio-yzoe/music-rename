from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from music_rename.backup import (
    BackupLog,
    new_backup_path,
    plan_undo,
    read_backup,
    write_with_backup,
)
from music_rename.library import (
    LibraryError,
    OsascriptLibrary,
    chunked,
    explain_osascript_error,
    parse_tracks,
)
from music_rename.models import Change, Field
from tests.fakes import FakeLibrary, track


def current_map(lib: FakeLibrary) -> dict[tuple[str, Field], str]:
    out: dict[tuple[str, Field], str] = {}
    for t in lib.tracks:
        out[(t.persistent_id, "artist")] = t.artist
        out[(t.persistent_id, "album_artist")] = t.album_artist
    return out


def test_pending_is_written_before_the_app_is_called(tmp_path: Path) -> None:  # B001
    log = BackupLog(tmp_path / "b.jsonl")
    seen: list[int] = []

    class Spy(FakeLibrary):
        def write(self, changes):  # type: ignore[no-untyped-def]
            seen.append(len(log.path.read_text().splitlines()))
            return super().write(changes)

    lib = Spy([track(str(i), "ア") for i in range(250)])
    write_with_backup(lib, log, [Change(str(i), "artist", "ア", "A") for i in range(250)])
    assert seen == [200, 200 + 200 + 50]  # pending of chunk 1; then +results +pending of chunk 2


def test_results_recorded(tmp_path: Path) -> None:  # B002
    lib = FakeLibrary([track("1", "ア"), track("2", "X")])
    log = BackupLog(tmp_path / "b.jsonl")
    write_with_backup(
        lib,
        log,
        [
            Change("1", "artist", "ア", "A"),
            Change("2", "artist", "ア", "A"),
            Change("9", "artist", "ア", "A"),
        ],
    )
    statuses = {c.seq: c.status for c in read_backup(log.path).changes}
    assert statuses == {1: "done", 2: "conflict", 3: "error"}


def test_undo_restores_everything(tmp_path: Path) -> None:  # B003
    lib = FakeLibrary([track("1", "マドンナ", "マドンナ"), track("2", "エルトン", "X")])
    before = list(lib.tracks)
    log = BackupLog(tmp_path / "b.jsonl")
    write_with_backup(
        lib,
        log,
        [
            Change("1", "artist", "マドンナ", "Madonna"),
            Change("1", "album_artist", "マドンナ", "Madonna"),
            Change("2", "artist", "エルトン", "Elton"),
        ],
    )
    plan = plan_undo(read_backup(log.path), current_map(lib))
    lib.write(plan.changes)
    assert lib.tracks == before


def test_undo_reverse_order(tmp_path: Path) -> None:  # B004
    lib = FakeLibrary([track("1", "A")])
    log = BackupLog(tmp_path / "b.jsonl")
    write_with_backup(lib, log, [Change("1", "artist", "A", "B")])
    write_with_backup(lib, log, [Change("1", "artist", "B", "C")])
    plan = plan_undo(read_backup(log.path), current_map(lib))
    lib.write(plan.changes)
    assert lib.value("1", "artist") == "A"


def test_undo_leaves_values_changed_since(tmp_path: Path) -> None:  # B005
    lib = FakeLibrary([track("1", "ア"), track("2", "イ")])
    log = BackupLog(tmp_path / "b.jsonl")
    write_with_backup(
        lib, log, [Change("1", "artist", "ア", "A"), Change("2", "artist", "イ", "I")]
    )
    lib.write([Change("2", "artist", "I", "Hand Edited")])
    plan = plan_undo(read_backup(log.path), current_map(lib))
    assert [c.persistent_id for c in plan.changes] == ["1"]
    assert [m.change.persistent_id for m in plan.modified_since] == ["2"]


def test_pending_without_result(tmp_path: Path) -> None:  # B007
    log = BackupLog(tmp_path / "b.jsonl")
    log.record_pending([Change("1", "artist", "ア", "A"), Change("2", "artist", "イ", "I")])
    lib = FakeLibrary([track("1", "A"), track("2", "イ")])  # 1 was written, 2 was not
    plan = plan_undo(read_backup(log.path), current_map(lib))
    assert [(c.persistent_id, c.new) for c in plan.changes] == [("1", "ア")]
    assert plan.already_original == 1


def test_broken_lines_reported(tmp_path: Path) -> None:  # B101
    p = tmp_path / "b.jsonl"
    good = {"seq": 1, "pid": "1", "field": "artist", "old": "ア", "new": "A", "status": "pending"}
    p.write_text(json.dumps(good) + "\n{broken\n" + json.dumps({"seq": 1, "status": "done"}) + "\n")
    contents = read_backup(p)
    assert len(contents.changes) == 1
    assert contents.changes[0].status == "done"
    assert "line 2" in contents.problems[0]


def test_backup_path_unique(tmp_path: Path) -> None:
    fixed = datetime(2026, 1, 2, 3, 4, 5)
    a = new_backup_path(tmp_path, lambda: fixed)
    a.write_text("")
    b = new_backup_path(tmp_path, lambda: fixed)
    assert a.name == "20260102-030405.jsonl"
    assert b.name == "20260102-030405-2.jsonl"


# ---------------------------------------------------------------- library (osascript)


def completed(
    stdout: str = "", stderr: str = "", code: int = 0
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["osascript"], code, stdout, stderr)


def test_parse_tracks() -> None:  # L001
    out = json.dumps(
        {
            "persistentID": ["P1"],
            "name": ["Lucky Star"],
            "album": ["Madonna"],
            "artist": ["マドンナ"],
            "albumArtist": [None],
            "genre": ["Pop"],
        }
    )
    t = parse_tracks(out)[0]
    assert (t.persistent_id, t.artist, t.album_artist) == ("P1", "マドンナ", "")


def test_parse_tracks_mismatched_columns() -> None:
    out = json.dumps(
        {
            "persistentID": ["1", "2"],
            "name": ["a"],
            "album": [],
            "artist": [],
            "albumArtist": [],
            "genre": [],
        }
    )
    with pytest.raises(LibraryError):
        parse_tracks(out)


def test_chunks() -> None:  # L003
    changes = [Change(str(i), "artist", "a", "b") for i in range(450)]
    assert [len(c) for c in chunked(changes)] == [200, 200, 50]


def test_write_passes_data_through_a_file() -> None:  # L004, SEC101
    tricky = 'x"); Application("Finder").delete(); ("\\\n🎵'
    seen: dict[str, object] = {}

    def runner(args: list[str]) -> subprocess.CompletedProcess[str]:
        assert tricky not in " ".join(args)  # never on the command line / in script text
        data = json.loads(Path(args[-1]).read_text(encoding="utf-8"))
        seen["data"] = data
        return completed(json.dumps([{"status": "done", "message": ""}]))

    lib = OsascriptLibrary(runner)
    res = lib.write([Change("P1", "album_artist", "ア", tricky)])
    assert res[0].status == "done"
    assert seen["data"] == [{"pid": "P1", "field": "albumArtist", "old": "ア", "new": tricky}]


def test_write_result_count_mismatch() -> None:
    lib = OsascriptLibrary(lambda args: completed("[]"))
    with pytest.raises(LibraryError):
        lib.write([Change("P1", "artist", "a", "b")])


@pytest.mark.parametrize(
    ("stderr", "expected"),
    [
        ("execution error: Error: MUSIC_NOT_RUNNING (-2700)", "not running"),  # L101
        ("execution error: Not authorized to send Apple events to Music. (-1743)", "Automation"),
        ("something else", "osascript failed"),
    ],
)
def test_errors_explained(stderr: str, expected: str) -> None:  # L102
    lib = OsascriptLibrary(lambda args: completed(stderr=stderr, code=1))
    with pytest.raises(LibraryError, match=expected):
        lib.read_tracks()
    assert expected in explain_osascript_error(stderr)


def test_fake_library_conflict_contract() -> None:  # L002 (same contract as the JXA script)
    lib = FakeLibrary([track("1", "Madonna")])
    r = lib.write([Change("1", "artist", "マドンナ", "X")])
    assert r[0].status == "conflict"
    assert lib.value("1", "artist") == "Madonna"
