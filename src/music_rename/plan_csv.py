"""Plan CSV writing and reading/validation."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from music_rename.models import (
    ALL_FIELDS,
    ARTIST_FIELDS,
    TITLE_FIELDS,
    Action,
    Field,
    Proposal,
    TitleProposal,
)

COLUMNS = (
    "action",
    "original",
    "proposed",
    "confidence",
    "origin",
    "origin_reason",
    "source",
    "fields",
    "artist",
    "track_count",
    "sample_albums",
    "catalog_url",
    "note",
)
REQUIRED = ("action", "original", "proposed")
FORMULA_PREFIXES = ("=", "+", "-", "@")
SAMPLE_ALBUMS = 3


class PlanError(Exception):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class PlanRow:
    line: int
    action: Action
    original: str
    proposed: str
    fields: tuple[Field, ...]
    artist: str = ""  # name/album rows: the artist (after apply) whose tracks are changed

    @property
    def is_title(self) -> bool:
        return any(f in TITLE_FIELDS for f in self.fields)


def _notes(p: Proposal | TitleProposal) -> str:
    notes = list(p.notes)
    if p.proposed and p.proposed.startswith(FORMULA_PREFIXES):
        notes.append("value starts with a formula character; check it was not changed by Excel")
    return " / ".join(notes)


def proposal_row(p: Proposal) -> dict[str, str]:
    return {
        "action": p.action,
        "original": p.entry.original,
        "proposed": p.proposed or "",
        "confidence": p.confidence,
        "origin": p.origin,
        "origin_reason": p.origin_reason,
        "source": p.source or "",
        "fields": ";".join(f for f in ALL_FIELDS if f in p.entry.fields),
        "artist": "",
        "track_count": str(len(p.entry.track_ids)),
        "sample_albums": " | ".join(sorted(p.entry.albums)[:SAMPLE_ALBUMS]),
        "catalog_url": p.catalog_url,
        "note": _notes(p),
    }


def title_row(p: TitleProposal) -> dict[str, str]:
    return {
        "action": p.action,
        "original": p.original,
        "proposed": p.proposed or "",
        "confidence": p.confidence,
        "origin": "foreign",
        "origin_reason": p.origin_reason,
        "source": "itunes",
        "fields": p.target,
        "artist": p.artist,
        "track_count": str(p.track_count),
        "sample_albums": " | ".join(p.albums[:SAMPLE_ALBUMS]),
        "catalog_url": p.catalog_url,
        "note": _notes(p),
    }


def write_plan(
    path: Path, proposals: Iterable[Proposal], titles: Iterable[TitleProposal] = ()
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for p in proposals:
            w.writerow(proposal_row(p))
        for t in titles:
            w.writerow(title_row(t))


def _parse_fields(raw: str) -> tuple[Field, ...] | None:
    """Artist rows may list artist/album_artist (empty = both); title rows exactly one field."""
    parts = [p.strip() for p in raw.replace(",", ";").split(";") if p.strip()]
    if not parts:
        return ARTIST_FIELDS
    if all(p in ARTIST_FIELDS for p in parts):
        return tuple(cast("Field", p) for p in parts)
    for f in TITLE_FIELDS:
        if parts == [f]:
            return (f,)
    return None


def parse_plan(text: str) -> list[PlanRow]:
    """Parse and validate plan CSV text. Raises :class:`PlanError` with every problem."""
    if text.startswith("﻿"):
        text = text[1:]
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise PlanError([f"line 1: missing column(s): {', '.join(missing)}"])
    reader.fieldnames = header

    problems: list[str] = []
    rows: list[PlanRow] = []
    seen: dict[tuple[str, ...], int] = {}
    for raw in reader:
        line = reader.line_num
        action = (raw.get("action") or "").strip().lower()
        original = raw.get("original") or ""
        proposed = raw.get("proposed") or ""
        if action not in ("apply", "skip"):
            problems.append(f"line {line}: action must be 'apply' or 'skip' (got {action!r})")
            continue
        if not original:
            problems.append(f"line {line}: original is empty")
            continue
        fields = _parse_fields(raw.get("fields") or "")
        if fields is None:
            problems.append(f"line {line}: unknown value in fields ({raw.get('fields')!r})")
            continue
        artist = raw.get("artist") or ""  # kept verbatim: compared exactly with the library
        row = PlanRow(line, cast("Action", action), original, proposed, fields, artist)
        if row.is_title and not artist.strip():
            problems.append(f"line {line}: artist is empty for a {fields[0]} row")
            continue
        key = (fields[0], original, artist) if row.is_title else ("artist", original)
        if key in seen:
            problems.append(f"line {line}: duplicate row (also on line {seen[key]})")
            continue
        seen[key] = line
        if action == "apply" and not proposed.strip():
            problems.append(f"line {line}: action is apply but proposed is empty")
            continue
        rows.append(row)
    if problems:
        raise PlanError(problems)
    return rows


def read_plan(path: Path) -> list[PlanRow]:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise PlanError([f"{path}: not UTF-8 ({e})"]) from e
    except OSError as e:
        raise PlanError([f"{path}: {e.strerror}"]) from e
    return parse_plan(text)
