"""scan -> resolve -> decide -> (CSV) -> apply."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from music_rename.backup import BackupLog, new_backup_path, write_with_backup
from music_rename.config import MatchingConfig
from music_rename.katakana import has_japanese_script, has_katakana, normalize, split_collab
from music_rename.library import LibraryGateway
from music_rename.matcher import score
from music_rename.models import (
    ARTIST_FIELDS,
    CONFIDENCE_ORDER,
    TITLE_FIELDS,
    Action,
    Candidate,
    Change,
    Confidence,
    Field,
    NameEntry,
    OriginCode,
    OriginResult,
    Proposal,
    Resolution,
    TitleProposal,
    TrackRef,
    WriteResult,
    min_confidence,
)
from music_rename.origin import OriginJudge
from music_rename.plan_csv import PlanRow
from music_rename.sources.base import NameSource, SongVerifier, SourceError, TitleSource
from music_rename.titles import Step, TitlePlanner

Progress = Callable[[str], None]

VARIOUS_ARTISTS = frozenset(
    normalize(v).casefold()
    for v in ("Various Artists", "V.A.", "VA", "ヴァリアス・アーティスト", "オムニバス")
)
MAX_CANDIDATES = 3


def _is_various(name: str) -> bool:
    return normalize(name).casefold() in VARIOUS_ARTISTS


def collect_entries(tracks: Iterable[TrackRef], fields: Sequence[Field]) -> list[NameEntry]:
    """Group tracks by each unique katakana-containing field value."""
    acc: dict[str, dict[str, set[str]]] = {}
    ids: dict[str, list[str]] = {}
    artist_fields = [f for f in fields if f in ARTIST_FIELDS]
    for t in tracks:
        for f in artist_fields:
            value = t.get(f)
            if not value or not has_katakana(value):
                continue
            a = acc.setdefault(
                value, {"fields": set(), "albums": set(), "titles": set(), "genres": set()}
            )
            a["fields"].add(f)
            if t.album and not _is_various(t.album_artist):
                a["albums"].add(t.album)
            if t.name:
                a["titles"].add(t.name)
            if t.genre:
                a["genres"].add(t.genre)
            track_ids = ids.setdefault(value, [])
            if not track_ids or track_ids[-1] != t.persistent_id:
                track_ids.append(t.persistent_id)
    return [
        NameEntry(
            original=value,
            fields=frozenset(f for f in ("artist", "album_artist") if f in a["fields"]),
            track_ids=tuple(ids[value]),
            albums=frozenset(a["albums"]),
            titles=frozenset(a["titles"]),
            genres=frozenset(a["genres"]),
        )
        for value, a in sorted(acc.items())
    ]


def _same_name(a: str, b: str) -> bool:
    return (
        unicodedata.normalize("NFKC", a).casefold() == unicodedata.normalize("NFKC", b).casefold()
    )


@dataclass
class Resolver:
    """Finds the English name for one katakana name, scored against the library entry."""

    source: NameSource
    matching: MatchingConfig
    overrides: dict[str, str] = field(default_factory=dict)

    def resolve_name(self, name: str, entry: NameEntry, *, lead: bool = True) -> Resolution:
        """``lead=False`` for secondary collaborators: the albums belong to the lead artist."""
        override = self.overrides.get(name) or self.overrides.get(normalize(name))
        if override:
            return Resolution(
                override, "high", Candidate(override, "", None, "dictionary"), "user dictionary"
            )
        try:
            candidates = self.source.search_artist(name)
        except SourceError as e:
            return Resolution(None, "none", None, f"search failed: {e}", failed=True)
        if not candidates:
            return Resolution(None, "none", None, "no candidate found")
        best: Resolution | None = None
        for rank, cand in enumerate(candidates[:MAX_CANDIDATES]):
            try:
                titles = self.source.catalog_titles(cand)
            except SourceError as e:
                note = f"catalog lookup failed: {e}"
                result = Resolution(cand.name, "low", cand, note, failed=True)
            else:
                s = score(
                    entry.albums,
                    entry.titles,
                    titles,
                    self.matching,
                    top_candidate=rank == 0,
                    albums_are_own=lead,
                )
                result = Resolution(cand.name, s.confidence, cand)
            if (
                best is None
                or CONFIDENCE_ORDER[result.confidence] > CONFIDENCE_ORDER[best.confidence]
            ):
                best = result
            if best.confidence == "high":
                break
        assert best is not None  # noqa: S101 (candidates is non-empty)
        return best


@dataclass(frozen=True)
class PartResult:
    name: str
    resolution: Resolution | None  # None: part has no katakana and is kept as is


@dataclass(frozen=True)
class EntryResolution:
    proposed: str | None
    confidence: Confidence
    parts: tuple[PartResult, ...]
    notes: tuple[str, ...]

    @property
    def candidates(self) -> list[Candidate]:
        return [
            p.resolution.candidate for p in self.parts if p.resolution and p.resolution.candidate
        ]


def resolve_entry(resolver: Resolver, entry: NameEntry) -> EntryResolution:
    original = entry.original
    split = split_collab(original)
    whole = resolver.resolve_name(original, entry)
    whole_result = EntryResolution(
        whole.proposed,
        whole.confidence,
        (PartResult(original, whole),),
        (whole.note,) if whole.note else (),
    )
    if not split.is_collab:
        return whole_result
    # A collaboration may only be replaced as a whole by a name that is itself a collaboration
    # (e.g. "Simon & Garfunkel"); otherwise "Elton John & Kiki Dee" would lose Kiki Dee.
    whole_ok = whole.proposed is not None and split_collab(whole.proposed).is_collab
    if whole_ok and whole.confidence == "high":
        return whole_result

    parts: list[PartResult] = []
    names: list[str] = []
    notes: list[str] = []
    confidences: list[Confidence] = []
    for index, part in enumerate(split.names):
        if not has_katakana(part):
            parts.append(PartResult(part, None))
            names.append(part)
            continue
        r = resolver.resolve_name(part.strip(), entry, lead=index == 0)
        parts.append(PartResult(part, r))
        confidences.append(r.confidence)
        if r.proposed is None:
            names.append(part)
            notes.append(f"{part.strip()}: {r.note or 'no candidate'}")
        else:
            # keep surrounding whitespace of the original piece
            lead = part[: len(part) - len(part.lstrip())]
            trail = part[len(part.rstrip()) :]
            names.append(lead + r.proposed + trail)
    conf = min_confidence(confidences)
    split_result = EntryResolution(split.join(names), conf, tuple(parts), tuple(notes))
    # On a tie prefer the catalog's own spelling of the act (e.g. "John Mayall & The
    # Bluesbreakers") over parts glued together (which may even duplicate a name).
    if whole_ok and CONFIDENCE_ORDER[whole.confidence] >= CONFIDENCE_ORDER[conf]:
        return whole_result
    return split_result


def _credit_resolution(original: str, credit: str, title: str) -> EntryResolution:
    """A proposal taken from the English credit of a library song."""
    note = f"from song credit: {title}"
    cand = Candidate(credit, "", None, "itunes")
    return EntryResolution(
        credit, "high", (PartResult(original, Resolution(credit, "high", cand, note)),), (note,)
    )


def _usable_credit(original: str, credits: Sequence[str]) -> str | None:
    """The single English credit of a song, unless it names more acts than the original.

    A credit with extra names ("... & Eric Clapton") belongs to that one song, not the act.
    """
    names = {c for c in credits if not has_katakana(c) and not has_japanese_script(c)}
    if len(names) != 1:
        return None
    credit = names.pop()
    if len(split_collab(credit).names) > len(split_collab(original).names):
        return None
    return credit


def confirm_by_song(resolver: Resolver, entry: NameEntry, res: EntryResolution) -> EntryResolution:
    """Check a weak proposal against the credit of a song the library actually has.

    The catalog's artist list can miss the songs we have (prolific artists, compilations,
    collaborations), so look the song itself up: same title, same katakana credit.
    "medium" becomes "high" when the English credit equals the proposal. A "low"/"none"
    collaboration (split wrongly: "&オールスターズ" -> "Southern All Stars") is replaced
    by the credit itself ("Louis Armstrong and His All Stars").
    """
    source = resolver.source
    limit = resolver.matching.verify_titles
    medium = res.confidence == "medium" and res.proposed is not None
    # Only collaborations: a single katakana name with no good candidate is often a
    # Japanese act, and its song credits would be romaji.
    weak = res.confidence in ("low", "none") and split_collab(entry.original).is_collab
    if not (medium or weak) or limit <= 0 or not isinstance(source, SongVerifier):
        return res
    for title in sorted(entry.titles)[:limit]:
        try:
            credits = source.credited_names(entry.original, title)
        except SourceError as e:
            return replace(res, notes=(*res.notes, f"song check failed: {e}"))
        if medium:
            if any(_same_name(c, res.proposed or "") for c in credits):
                note = f"confirmed by song: {title}"
                return replace(res, confidence="high", notes=(*res.notes, note))
            continue
        credit = _usable_credit(entry.original, credits)
        if credit is not None:
            return _credit_resolution(entry.original, credit, title)
    return res


def judge_origin(judge: OriginJudge, entry: NameEntry, res: EntryResolution) -> OriginResult:
    results: list[OriginResult] = []
    for p in res.parts:
        if p.resolution is None:
            continue
        cand = p.resolution.candidate
        if cand is not None and (has_katakana(cand.name) or has_japanese_script(cand.name)):
            results.append(
                OriginResult("jp", f"catalog has no English name ({cand.name})", code="jp_text")
            )
            continue
        genres = set(entry.genres)
        if cand is not None and cand.genre:
            genres.add(cand.genre)
        results.append(judge.judge(p.name.strip(), genres, cand.name if cand else None))
    if not results:
        return OriginResult("unknown", "no katakana part")
    for wanted in ("jp", "unknown"):
        hits = [r for r in results if r.origin == wanted]
        if hits:
            return OriginResult(
                hits[0].origin,
                " / ".join(r.reason for r in hits),
                code=hits[0].code,
                failed=any(r.failed for r in hits),
            )
    return OriginResult(
        "foreign", " / ".join(r.reason for r in results), weak=any(r.weak for r in results)
    )


def default_action(
    origin: str, confidence: Confidence, proposed: str | None, original: str, *, review: bool
) -> Action:
    if origin == "jp" or proposed is None or proposed == original or confidence == "none":
        return "skip"
    if review:
        return "apply" if confidence == "high" else "skip"
    return "apply"


def make_proposal(
    entry: NameEntry,
    res: EntryResolution,
    origin: OriginResult,
    *,
    review: bool,
) -> Proposal:
    proposed = res.proposed
    notes = list(res.notes)
    if proposed is not None and _same_name(proposed, entry.original):
        notes.append("already in the proposed form")
    cands = res.candidates
    source = cands[0].source if cands else None
    urls = [c.url for c in cands if c.url]
    return Proposal(
        entry=entry,
        proposed=proposed,
        confidence=res.confidence,
        origin=origin.origin,
        origin_reason=origin.reason,
        action="skip"
        if origin.failed or (review and origin.weak)
        else default_action(origin.origin, res.confidence, proposed, entry.original, review=review),
        source=source,
        catalog_url=" ".join(urls),
        notes=tuple(notes),
        origin_code=origin.code,
        weak_origin=origin.weak,
        lookup_failed=origin.failed
        or any(p.resolution is not None and p.resolution.failed for p in res.parts),
    )


def excluded_proposal(entry: NameEntry, reason: str, code: OriginCode) -> Proposal:
    return Proposal(
        entry=entry,
        proposed=None,
        confidence="none",
        origin="jp",
        origin_reason=reason,
        action="skip",
        source=None,
        catalog_url="",
        origin_code=code,
    )


@dataclass
class Planner:
    resolver: Resolver
    judge: OriginJudge
    progress: Progress = lambda _msg: None
    on_step: Step = lambda _phase, _index, _total, _name: None

    def plan(self, entries: Sequence[NameEntry], *, review: bool) -> list[Proposal]:
        proposals: list[Proposal] = []
        total = len(entries)
        for i, entry in enumerate(entries, start=1):
            self.on_step("artists", i, total, entry.original)
            if normalize(entry.original).casefold() in self.judge.exclude:
                p = excluded_proposal(entry, "excluded by config", "excluded")
            elif has_japanese_script(entry.original):
                p = excluded_proposal(entry, "contains kanji/hiragana", "jp_text")
            else:
                res = confirm_by_song(self.resolver, entry, resolve_entry(self.resolver, entry))
                origin = judge_origin(self.judge, entry, res)
                p = make_proposal(entry, res, origin, review=review)
            proposals.append(p)
            arrow = p.proposed or "(no candidate)"
            status = f"{p.confidence}, {p.origin}, {p.action}"
            self.progress(f"[{i}/{total}] {entry.original} -> {arrow} ({status})")
        return proposals

    def plan_titles(
        self,
        tracks: Sequence[TrackRef],
        proposals: Sequence[Proposal],
        fields: Sequence[Field],
    ) -> list[TitleProposal]:
        """Song/album titles of non-Japanese artists (needs a source with album lookups)."""
        source = self.resolver.source
        if not any(f in TITLE_FIELDS for f in fields) or not isinstance(source, TitleSource):
            return []
        planner = TitlePlanner(source, self.judge, self.progress, self.on_step)
        return planner.plan(tracks, proposals, fields)


# ---------------------------------------------------------------- apply


@dataclass(frozen=True)
class ApplySummary:
    changes: list[Change]
    results: list[WriteResult]
    backup_path: Path | None

    def count(self, status: str) -> int:
        return sum(1 for r in self.results if r.status == status)


def build_changes(
    rows: Sequence[PlanRow], tracks: Iterable[TrackRef], fields: Sequence[Field]
) -> list[Change]:
    """Changes for every track whose field *currently* equals an approved row's original.

    Song/album rows only touch tracks of their ``artist`` as it will be after this apply
    (artist rows in the same plan are taken into account).
    """
    approved = [r for r in rows if r.action == "apply" and r.proposed != r.original]
    artist_rows = {r.original: r for r in approved if not r.is_title}
    title_rows = {(r.fields[0], r.original, r.artist): r for r in approved if r.is_title}
    changes: list[Change] = []
    for t in tracks:
        new_artist = t.artist
        for f in fields:
            if f in TITLE_FIELDS:
                continue
            row = artist_rows.get(t.get(f))
            if row is not None and f in row.fields:
                changes.append(Change(t.persistent_id, f, row.original, row.proposed))
                if f == "artist":
                    new_artist = row.proposed
        for f in fields:
            if f not in TITLE_FIELDS:
                continue
            title_row = title_rows.get((f, t.get(f), new_artist))
            if title_row is not None:
                changes.append(Change(t.persistent_id, f, title_row.original, title_row.proposed))
    return changes


def apply_rows(
    library: LibraryGateway,
    rows: Sequence[PlanRow],
    fields: Sequence[Field],
    backup_dir: Path,
    *,
    dry_run: bool,
    on_progress: Callable[[int, int], None] = lambda _done, _total: None,
) -> ApplySummary:
    tracks = library.read_tracks()  # re-read: only tracks that still match are changed
    changes = build_changes(rows, tracks, fields)
    if dry_run or not changes:
        return ApplySummary(changes, [], None)
    log = BackupLog(new_backup_path(backup_dir))
    results = write_with_backup(library, log, changes, on_progress)
    return ApplySummary(changes, results, log.path)


def proposals_to_rows(
    proposals: Sequence[Proposal], titles: Sequence[TitleProposal] = ()
) -> list[PlanRow]:
    rows = [
        PlanRow(
            line=i,
            action=p.action,
            original=p.entry.original,
            proposed=p.proposed or "",
            fields=tuple(f for f in ARTIST_FIELDS if f in p.entry.fields),
        )
        for i, p in enumerate(proposals, start=2)
    ]
    first = len(rows) + 2
    rows += [
        PlanRow(
            line=first + i,
            action=t.action,
            original=t.original,
            proposed=t.proposed or "",
            fields=(t.target,),
            artist=t.artist,
        )
        for i, t in enumerate(titles)
    ]
    return rows


def uncertain_applied(proposals: Sequence[Proposal]) -> dict[Confidence, int]:
    counts: dict[Confidence, int] = {}
    for p in proposals:
        if p.action == "apply" and p.confidence in ("low", "medium"):
            counts[p.confidence] = counts.get(p.confidence, 0) + 1
    return counts
