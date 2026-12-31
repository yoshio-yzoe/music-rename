"""Machine-readable entry point for the Mac app: JSON in, one JSON object per line out.

Not part of the public CLI. Every message carries codes, never sentences: the app owns the
wording. The first line is always ``hello`` with the protocol number.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, TextIO, cast

from music_rename import __version__
from music_rename.backup import (
    BackupContents,
    BackupLog,
    current_values,
    new_backup_path,
    plan_undo,
    read_backup,
    write_with_backup,
)
from music_rename.cli import EXIT_ENV, EXIT_INPUT, EXIT_INTERRUPTED, EXIT_OK, default_planner
from music_rename.config import CliOverrides, Config, ConfigError, load_config
from music_rename.http import HttpError, Response, Transport, urllib_transport
from music_rename.library import LibraryError, LibraryGateway, OsascriptLibrary
from music_rename.models import (
    ALL_FIELDS,
    ARTIST_FIELDS,
    TITLE_FIELDS,
    Change,
    Field,
    Proposal,
    TitleProposal,
    WriteResult,
)
from music_rename.pipeline import Planner, apply_rows, collect_entries
from music_rename.plan_csv import PlanRow
from music_rename.titles import Step

PROTOCOL = 1
OFFLINE_AFTER = 3  # consecutive connection failures before giving up
MAX_LISTED_FAILURES = 200
HISTORY_SAMPLES = 3
SAMPLE_ALBUMS = 3
STAMP_FORMAT = "%Y%m%d-%H%M%S"
STAMP_LENGTH = 15  # "20261231-104051"; a suffix such as "-2" may follow

Group = Literal["ready", "check", "japanese"]


class BadRequestError(Exception):
    """The app sent something this version cannot act on."""


class OfflineError(Exception):
    """The network is unreachable. Not a HttpError, so no lookup turns it into "not found"."""


@dataclass
class OfflineGuard:
    """Stops the run after several connection failures in a row (any HTTP reply resets it)."""

    transport: Transport = urllib_transport
    limit: int = OFFLINE_AFTER
    failures: int = 0

    def __call__(self, url: str, headers: Mapping[str, str], timeout: float) -> Response:
        try:
            response = self.transport(url, headers, timeout)
        except HttpError as e:
            self.failures += 1
            if self.failures >= self.limit:
                raise OfflineError(str(e)) from e
            raise
        self.failures = 0
        return response


BridgePlannerFactory = Callable[[Config, Step], Planner]


def _default_planner(cfg: Config, on_step: Step) -> Planner:
    planner = default_planner(cfg, False, lambda _msg: None, OfflineGuard())
    planner.on_step = on_step
    return planner


# ---------------------------------------------------------------- rows


@dataclass(frozen=True)
class AppRow:
    """One list row as the app sends it back.

    ``planned`` is the artist name title rows were looked up under (see :func:`to_plan_rows`).
    """

    original: str
    proposed: str
    planned: str
    fields: tuple[Field, ...]
    artist: str
    checked: bool

    @property
    def is_title(self) -> bool:
        return any(f in TITLE_FIELDS for f in self.fields)


def _artist_group(p: Proposal) -> tuple[Group, str]:
    if p.action == "apply":
        return "ready", "matched"
    if p.origin == "jp":
        return "japanese", p.origin_code or "jp_database"
    if p.lookup_failed:
        return "check", "lookup_failed"
    if p.proposed and p.weak_origin and p.confidence == "high":
        return "check", "maybe_japanese"
    return "check", "weak_match" if p.proposed else "no_candidate"


def artist_message(index: int, p: Proposal) -> dict[str, object]:
    group, reason = _artist_group(p)
    checked = p.action == "apply"
    return {
        "type": "row",
        "id": f"a{index}",
        "kind": "artist",
        "original": p.entry.original,
        "proposed": p.proposed or "",
        "planned": (p.proposed or "") if checked else p.entry.original,
        "fields": [f for f in ARTIST_FIELDS if f in p.entry.fields],
        "artist": "",
        "group": group,
        "reason": reason,
        "checked": checked,
        "tracks": len(p.entry.track_ids),
        "albums": sorted(p.entry.albums)[:SAMPLE_ALBUMS],
        "urls": p.catalog_url.split(),
    }


def title_message(index: int, t: TitleProposal) -> dict[str, object]:
    checked = t.action == "apply"
    return {
        "type": "row",
        "id": f"t{index}",
        "kind": "song" if t.target == "name" else "album",
        "original": t.original,
        "proposed": t.proposed or "",
        "planned": "",
        "fields": [t.target],
        "artist": t.artist,
        "group": "ready" if checked else "check",
        "reason": "matched" if checked else "weak_match" if t.proposed else "no_candidate",
        "checked": checked,
        "tracks": t.track_count,
        "albums": list(t.albums[:SAMPLE_ALBUMS]),
        "urls": t.catalog_url.split(),
    }


def _parse_row(raw: object) -> AppRow:
    if not isinstance(raw, dict):
        msg = "row is not an object"
        raise BadRequestError(msg)
    d = cast("dict[str, object]", raw)

    def text(key: str) -> str:
        value = d.get(key)
        if not isinstance(value, str):
            msg = f"row.{key} must be a string"
            raise BadRequestError(msg)
        return value

    fields = d.get("fields")
    checked = d.get("checked")
    if not isinstance(fields, list) or not fields or any(f not in ALL_FIELDS for f in fields):
        msg = "row.fields is invalid"
        raise BadRequestError(msg)
    if not isinstance(checked, bool):
        msg = "row.checked must be true or false"
        raise BadRequestError(msg)
    row = AppRow(
        original=text("original"),
        proposed=text("proposed").strip(),
        planned=text("planned"),
        fields=tuple(cast("Field", f) for f in fields),
        artist=text("artist"),
        checked=checked,
    )
    if not row.original or (row.checked and not row.proposed):
        msg = "a checked row needs a new value"
        raise BadRequestError(msg)
    return row


def parse_rows(text: str) -> list[AppRow]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        msg = f"invalid JSON: {e}"
        raise BadRequestError(msg) from e
    rows = data.get("rows") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        msg = "rows is missing"
        raise BadRequestError(msg)
    return [_parse_row(r) for r in rows]


def to_plan_rows(rows: Sequence[AppRow]) -> list[PlanRow]:
    """Checked rows, with title rows pointed at the artist names that will really be there.

    Title rows were looked up under the artist name *after* the proposed rename. If the user
    unchecks or edits that artist row, the tracks end up under another name and the titles
    would silently not match.
    """
    actual: dict[str, set[str]] = {}
    for r in rows:
        if "artist" in r.fields:
            actual.setdefault(r.planned, set()).add(r.proposed if r.checked else r.original)
    out: list[PlanRow] = []
    for r in rows:
        if not r.checked:
            continue
        artists = sorted({r.artist} | actual.get(r.artist, set())) if r.is_title else [""]
        out.extend(PlanRow(len(out), "apply", r.original, r.proposed, r.fields, a) for a in artists)
    return out


# ---------------------------------------------------------------- history


def _backup_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.jsonl"), reverse=True)


def _backup_time(path: Path) -> datetime:
    try:
        return datetime.strptime(path.stem[:STAMP_LENGTH], STAMP_FORMAT)
    except ValueError:
        return datetime.fromtimestamp(path.stat().st_mtime)


def _written(contents: BackupContents) -> set[Change]:
    return {c.change for c in contents.changes if c.status in ("done", "pending")}


def _is_undo(changes: set[Change], earlier: Sequence[set[Change]]) -> bool:
    """An undo is logged like any rename; it is one whose changes all reverse an earlier log."""
    reverse = {Change(c.persistent_id, c.field, c.new, c.old) for c in changes}
    return any(reverse <= e for e in earlier)


def find_backup(directory: Path, backup_id: str) -> Path:
    """Only files listed by ``history`` can be chosen, so an id can never leave the folder."""
    for path in _backup_files(directory):
        if path.name == backup_id:
            return path
    msg = "unknown backup"
    raise BadRequestError(msg)


# ---------------------------------------------------------------- commands


@dataclass
class Bridge:
    out: TextIO
    library: LibraryGateway
    planner_factory: BridgePlannerFactory
    now: Callable[[], datetime] = datetime.now

    def send(self, message: Mapping[str, object]) -> None:
        # ASCII-only JSON: the pipe's text encoding cannot damage it.
        print(json.dumps(message), file=self.out, flush=True)

    def _step(self, phase: str, index: int, total: int, name: str) -> None:
        self.send(
            {"type": "progress", "phase": phase, "index": index, "total": total, "name": name}
        )

    def _written(self, done: int, total: int) -> None:
        self._step("writing", done, total, "")

    def plan(self, cfg: Config, *, titles: bool) -> None:
        fields = ALL_FIELDS if titles else ARTIST_FIELDS
        self._step("reading", 0, 0, "")
        tracks = self.library.read_tracks()
        planner = self.planner_factory(cfg, self._step)
        proposals = planner.plan(collect_entries(tracks, fields), review=True)
        title_proposals = planner.plan_titles(tracks, proposals, fields)
        for i, p in enumerate(proposals):
            self.send(artist_message(i, p))
        for i, t in enumerate(title_proposals):
            self.send(title_message(i, t))
        self.send({"type": "done", "rows": len(proposals) + len(title_proposals)})

    def apply(self, cfg: Config, rows: Sequence[AppRow], *, dry_run: bool) -> None:
        summary = apply_rows(
            self.library,
            to_plan_rows(rows),
            ALL_FIELDS,
            cfg.backup_dir,
            dry_run=dry_run,
            on_progress=self._written,
        )
        if dry_run:
            self.send(
                {
                    "type": "preview",
                    "tracks": len({c.persistent_id for c in summary.changes}),
                    "changes": len(summary.changes),
                }
            )
            return
        backup = summary.backup_path.name if summary.backup_path else ""
        self._send_result(summary.results, backup=backup, kept=0)

    def _send_result(self, results: Sequence[WriteResult], *, backup: str, kept: int) -> None:
        failed = [r for r in results if r.status != "done"]
        done = [r for r in results if r.status == "done"]
        self.send(
            {
                "type": "result",
                "tracks": len({r.change.persistent_id for r in done}),
                "changes": len(done),
                "failed": len(failed),
                "kept": kept,
                "backup": backup,
                "failures": [
                    {"old": r.change.old, "new": r.change.new, "code": r.status}
                    for r in failed[:MAX_LISTED_FAILURES]
                ],
            }
        )

    def history(self, cfg: Config) -> None:
        files = _backup_files(cfg.backup_dir)
        current = current_values(self.library.read_tracks()) if files else {}
        logs = [(path, read_backup(path)) for path in files]
        written = [_written(contents) for _, contents in logs]
        for i, (path, contents) in enumerate(logs):
            if not written[i]:
                continue
            samples = list(dict.fromkeys((c.change.old, c.change.new) for c in contents.changes))
            self.send(
                {
                    "type": "history",
                    "id": path.name,
                    "date": _backup_time(path).isoformat(timespec="seconds"),
                    "tracks": len({c.persistent_id for c in written[i]}),
                    "restorable": len(
                        {c.persistent_id for c in plan_undo(contents, current).changes}
                    ),
                    "is_undo": _is_undo(written[i], written[i + 1 :]),
                    "samples": [{"old": o, "new": n} for o, n in samples[:HISTORY_SAMPLES]],
                }
            )
        self.send({"type": "done", "rows": sum(1 for w in written if w)})

    def undo(self, cfg: Config, backup_id: str) -> None:
        contents = read_backup(find_backup(cfg.backup_dir, backup_id))
        plan = plan_undo(contents, current_values(self.library.read_tracks()))
        kept = len({c.change.persistent_id for c in plan.modified_since})
        results: list[WriteResult] = []
        name = ""
        if plan.changes:
            log = BackupLog(new_backup_path(cfg.backup_dir, self.now))
            name = log.path.name
            results = write_with_backup(self.library, log, plan.changes, self._written)
        self._send_result(results, backup=name, kept=kept)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="music-rename-bridge")
    parser.add_argument("--config", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("--titles", action="store_true")
    sub.add_parser("preview")
    sub.add_parser("apply")
    sub.add_parser("history")
    undo = sub.add_parser("undo")
    undo.add_argument("backup")
    return parser


def _run(bridge: Bridge, ns: argparse.Namespace, stdin: TextIO) -> None:
    # The app ships without the MusicKit extra, so it always uses the public search API.
    cfg = load_config(ns.config, CliOverrides(source="itunes"))
    if ns.command == "plan":
        bridge.plan(cfg, titles=ns.titles)
    elif ns.command in ("preview", "apply"):
        bridge.apply(cfg, parse_rows(stdin.read()), dry_run=ns.command == "preview")
    elif ns.command == "history":
        bridge.history(cfg)
    else:
        bridge.undo(cfg, ns.backup)


def main(
    argv: Sequence[str] | None = None,
    *,
    library: LibraryGateway | None = None,
    planner_factory: BridgePlannerFactory | None = None,
    stdin: TextIO | None = None,
    out: TextIO | None = None,
    now: Callable[[], datetime] = datetime.now,
) -> int:
    ns = build_parser().parse_args(argv)
    bridge = Bridge(
        out=out or sys.stdout,
        library=library or OsascriptLibrary(),
        planner_factory=planner_factory or _default_planner,
        now=now,
    )

    def fail(code: str, detail: str, status: int) -> int:
        bridge.send({"type": "error", "code": code, "detail": detail})
        return status

    try:
        bridge.send({"type": "hello", "protocol": PROTOCOL, "version": __version__})
        _run(bridge, ns, stdin or sys.stdin)
    except BadRequestError as e:
        return fail("bad_request", str(e), EXIT_INPUT)
    except ConfigError as e:
        return fail("config_error", "\n".join(e.problems), EXIT_ENV)
    except LibraryError as e:
        return fail(e.code, str(e), EXIT_ENV)
    except OfflineError as e:
        return fail("offline", str(e), EXIT_ENV)
    except KeyboardInterrupt:
        return fail("cancelled", "", EXIT_INTERRUPTED)
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
