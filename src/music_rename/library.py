"""Access to the macOS Music app through JXA (osascript)."""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Protocol, cast

from music_rename.models import Change, LibraryErrorCode, TrackRef, WriteResult, WriteStatus

CHUNK_SIZE = 200
_JXA_FIELD = {"artist": "artist", "album_artist": "albumArtist", "name": "name", "album": "album"}


class LibraryError(Exception):
    """The Music app cannot be used (not running, permission denied, script failure)."""

    def __init__(self, message: str, code: LibraryErrorCode = "other") -> None:
        super().__init__(message)
        self.code: LibraryErrorCode = code


class LibraryGateway(Protocol):
    def read_tracks(self) -> list[TrackRef]: ...

    def write(self, changes: Sequence[Change]) -> list[WriteResult]:
        """Write one chunk. Each change is applied only if the current value equals ``old``."""
        ...


Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def default_runner(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, check=False, timeout=3600)


def _script_path(name: str) -> str:
    return str(resources.files("music_rename.jxa").joinpath(name))


def osascript_error_code(stderr: str) -> LibraryErrorCode:
    if "MUSIC_NOT_RUNNING" in stderr:
        return "music_not_running"
    if "-1743" in stderr or "Not authorized" in stderr:
        return "permission_denied"
    if "-600" in stderr:
        return "music_not_running"
    return "other"


def explain_osascript_error(stderr: str) -> str:
    code = osascript_error_code(stderr)
    if code == "music_not_running":
        return "The Music app is not running. Open Music and try again."
    if code == "permission_denied":
        return (
            "Permission denied to control Music. Allow it in System Settings > "
            "Privacy & Security > Automation (enable Music for your terminal app)."
        )
    return f"osascript failed: {stderr.strip()}"


def _str_list(data: dict[str, object], key: str) -> list[str]:
    value = data.get(key)
    if not isinstance(value, list):
        msg = f"unexpected osascript output: {key} missing"
        raise LibraryError(msg)
    return [v if isinstance(v, str) else "" for v in value]


def parse_tracks(output: str) -> list[TrackRef]:
    try:
        data = json.loads(output)
    except json.JSONDecodeError as e:
        msg = f"unexpected osascript output: {e}"
        raise LibraryError(msg) from e
    if not isinstance(data, dict):
        msg = "unexpected osascript output"
        raise LibraryError(msg)
    d = cast("dict[str, object]", data)
    cols = [_str_list(d, k) for k in ("persistentID", "name", "album", "artist", "albumArtist")]
    genre = _str_list(d, "genre")
    n = len(cols[0])
    if any(len(c) != n for c in [*cols, genre]):
        msg = "unexpected osascript output: column lengths differ"
        raise LibraryError(msg)
    return [
        TrackRef(cols[0][i], cols[1][i], cols[2][i], cols[3][i], cols[4][i], genre[i])
        for i in range(n)
    ]


def parse_write_results(output: str, changes: Sequence[Change]) -> list[WriteResult]:
    try:
        data = json.loads(output)
    except json.JSONDecodeError as e:
        msg = f"unexpected osascript output: {e}"
        raise LibraryError(msg) from e
    if not isinstance(data, list) or len(data) != len(changes):
        msg = "unexpected osascript output: result count mismatch"
        raise LibraryError(msg)
    results: list[WriteResult] = []
    for change, item in zip(changes, data, strict=True):
        status: WriteStatus = "error"
        message = "malformed result"
        if isinstance(item, dict):
            s = item.get("status")
            if s in ("done", "conflict", "error"):
                status = cast("WriteStatus", s)
            m = item.get("message")
            message = m if isinstance(m, str) else ""
        results.append(WriteResult(change, status, message))
    return results


@dataclass
class OsascriptLibrary:
    runner: Runner = default_runner

    def _run(self, script: str, *args: str) -> str:
        proc = self.runner(["osascript", "-l", "JavaScript", _script_path(script), *args])
        if proc.returncode != 0:
            raise LibraryError(
                explain_osascript_error(proc.stderr), osascript_error_code(proc.stderr)
            )
        return proc.stdout

    def read_tracks(self) -> list[TrackRef]:
        return parse_tracks(self._run("read_tracks.js"))

    def write(self, changes: Sequence[Change]) -> list[WriteResult]:
        if not changes:
            return []
        payload = [
            {"pid": c.persistent_id, "field": _JXA_FIELD[c.field], "old": c.old, "new": c.new}
            for c in changes
        ]
        # Data goes through a file, never through the script text: no injection, no ARG_MAX.
        with tempfile.TemporaryDirectory(prefix="music-rename-") as tmp:
            path = Path(tmp) / "changes.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return parse_write_results(self._run("write_tracks.js", str(path)), changes)


def chunked(items: Sequence[Change], size: int = CHUNK_SIZE) -> list[Sequence[Change]]:
    return [items[i : i + size] for i in range(0, len(items), size)]
