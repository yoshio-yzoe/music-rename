"""Real Music app tests. Run explicitly:

    MUSIC_RENAME_TEST_PID=<persistent id> uv run pytest -m music

The test writes a temporary artist value to that one track and always restores it.
"""

from __future__ import annotations

import os

import pytest

from music_rename.library import OsascriptLibrary
from music_rename.models import Change

pytestmark = pytest.mark.music


@pytest.fixture
def pid() -> str:
    value = os.environ.get("MUSIC_RENAME_TEST_PID")
    if not value:
        pytest.skip("set MUSIC_RENAME_TEST_PID to a track you are happy to edit temporarily")
    return value


def test_round_trip_write(pid: str) -> None:  # scenario 7
    lib = OsascriptLibrary()
    original = next(t for t in lib.read_tracks() if t.persistent_id == pid)
    temp = original.artist + " [music-rename test]"
    try:
        r = lib.write([Change(pid, "artist", original.artist, temp)])
        assert r[0].status == "done"
        now = next(t for t in lib.read_tracks() if t.persistent_id == pid)
        assert now.artist == temp
        conflict = lib.write([Change(pid, "artist", original.artist, "should not be written")])
        assert conflict[0].status == "conflict"
    finally:
        lib.write([Change(pid, "artist", temp, original.artist)])
    restored = next(t for t in lib.read_tracks() if t.persistent_id == pid)
    assert restored.artist == original.artist
