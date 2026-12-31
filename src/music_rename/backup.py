"""Write-ahead backup log (JSON Lines) and undo."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import cast

from music_rename.library import LibraryGateway, chunked
from music_rename.models import ALL_FIELDS, Change, Field, TrackRef, WriteResult


def new_backup_path(directory: Path, now: Callable[[], datetime] = datetime.now) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = now().strftime("%Y%m%d-%H%M%S")
    path = directory / f"{stamp}.jsonl"
    n = 1
    while path.exists():
        n += 1
        path = directory / f"{stamp}-{n}.jsonl"
    return path


@dataclass
class BackupLog:
    """Records every change as ``pending`` before it is written, then its result."""

    path: Path
    _seq: int = 0
    _seq_of: dict[int, int] = field(default_factory=dict)

    def _append(self, records: list[dict[str, object]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()

    def record_pending(self, changes: Sequence[Change]) -> list[int]:
        seqs: list[int] = []
        records: list[dict[str, object]] = []
        for c in changes:
            self._seq += 1
            seqs.append(self._seq)
            records.append(
                {
                    "seq": self._seq,
                    "pid": c.persistent_id,
                    "field": c.field,
                    "old": c.old,
                    "new": c.new,
                    "status": "pending",
                }
            )
        self._append(records)
        return seqs

    def record_results(self, seqs: Sequence[int], results: Sequence[WriteResult]) -> None:
        self._append(
            [
                {"seq": s, "status": r.status, "message": r.message}
                for s, r in zip(seqs, results, strict=True)
            ]
        )


def write_with_backup(
    library: LibraryGateway,
    log: BackupLog,
    changes: Sequence[Change],
    on_progress: Callable[[int, int], None] = lambda _done, _total: None,
) -> list[WriteResult]:
    """Write in chunks; each chunk is logged as pending before it is sent to the app."""
    results: list[WriteResult] = []
    for chunk in chunked(changes):
        seqs = log.record_pending(chunk)
        chunk_results = library.write(chunk)
        log.record_results(seqs, chunk_results)
        results.extend(chunk_results)
        on_progress(len(results), len(changes))
    return results


@dataclass(frozen=True)
class LoggedChange:
    seq: int
    change: Change
    status: str  # pending (no result recorded), done, conflict, error


@dataclass(frozen=True)
class BackupContents:
    changes: list[LoggedChange]
    problems: list[str]


def read_backup(path: Path) -> BackupContents:
    pending: dict[int, Change] = {}
    status: dict[int, str] = {}
    problems: list[str] = []
    with path.open(encoding="utf-8") as f:
        for lineno, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                problems.append(f"line {lineno}: not valid JSON, skipped")
                continue
            if not isinstance(rec, dict) or not isinstance(rec.get("seq"), int):
                problems.append(f"line {lineno}: unexpected record, skipped")
                continue
            seq = cast("int", rec["seq"])
            st = rec.get("status")
            if st == "pending":
                fld, pid, old, new = (
                    rec.get("field"),
                    rec.get("pid"),
                    rec.get("old"),
                    rec.get("new"),
                )
                if (
                    fld not in ALL_FIELDS
                    or not isinstance(pid, str)
                    or not isinstance(old, str)
                    or not isinstance(new, str)
                ):
                    problems.append(f"line {lineno}: incomplete change record, skipped")
                    continue
                pending[seq] = Change(pid, cast("Field", fld), old, new)
                status.setdefault(seq, "pending")
            elif isinstance(st, str):
                status[seq] = st
    changes = [LoggedChange(s, c, status[s]) for s, c in sorted(pending.items())]
    return BackupContents(changes, problems)


@dataclass(frozen=True)
class UndoPlan:
    changes: list[Change]
    already_original: int
    modified_since: list[LoggedChange]


def current_values(tracks: Iterable[TrackRef]) -> dict[tuple[str, Field], str]:
    return {(t.persistent_id, f): t.get(f) for t in tracks for f in ALL_FIELDS}


def plan_undo(contents: BackupContents, current: dict[tuple[str, Field], str]) -> UndoPlan:
    """Build revert changes, newest first, only where the value is still what we wrote."""
    state = dict(current)
    reverts: list[Change] = []
    already = 0
    modified: list[LoggedChange] = []
    for lc in reversed(contents.changes):
        if lc.status not in ("done", "pending"):
            continue
        key = (lc.change.persistent_id, lc.change.field)
        if key not in state:
            modified.append(lc)
            continue
        value = state[key]
        if value == lc.change.new and lc.change.new != lc.change.old:
            reverts.append(Change(key[0], key[1], value, lc.change.old))
            state[key] = lc.change.old
        elif value == lc.change.old:
            already += 1
        else:
            modified.append(lc)
    return UndoPlan(reverts, already, modified)
