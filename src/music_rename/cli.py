"""Command line interface."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

from music_rename import __version__
from music_rename.backup import (
    BackupLog,
    new_backup_path,
    plan_undo,
    read_backup,
    write_with_backup,
)
from music_rename.cache import Cache
from music_rename.config import (
    SOURCE_CHOICES,
    CliOverrides,
    Config,
    ConfigError,
    SourceChoice,
    load_config,
    parse_fields,
    parse_source,
)
from music_rename.http import HttpFetcher, RateLimiter
from music_rename.library import LibraryError, LibraryGateway, OsascriptLibrary
from music_rename.models import ALL_FIELDS, Field, Proposal, TitleProposal
from music_rename.origin import MusicBrainzClient, OriginJudge
from music_rename.pipeline import (
    ApplySummary,
    Planner,
    Resolver,
    apply_rows,
    collect_entries,
    proposals_to_rows,
    uncertain_applied,
)
from music_rename.plan_csv import PlanError, read_plan, write_plan
from music_rename.sources.base import NameSource, SourceConfigError
from music_rename.sources.itunes import ITunesSource
from music_rename.sources.musickit import DeveloperToken, MusicKitSource

EXIT_OK = 0
EXIT_INPUT = 1
EXIT_ENV = 2
EXIT_INTERRUPTED = 130


PlannerFactory = Callable[[Config, bool, Callable[[str], None]], Planner]


def default_planner(cfg: Config, refresh: bool, progress: Callable[[str], None]) -> Planner:
    limiter = RateLimiter(
        {
            "itunes.apple.com": cfg.rate_limit.itunes_interval_sec,
            "musicbrainz.org": cfg.rate_limit.musicbrainz_interval_sec,
            "api.music.apple.com": cfg.rate_limit.musickit_interval_sec,
        }
    )
    fetcher = HttpFetcher(limiter, Cache(cfg.cache_path, cfg.cache_ttl_days), refresh=refresh)
    source: NameSource
    if cfg.source == "musickit":
        token = DeveloperToken(cfg.musickit)
        token.get()  # fail early on missing settings / bad key
        source = MusicKitSource(fetcher, token, storefront=cfg.musickit.storefront)
    else:
        source = ITunesSource(fetcher, verify_country=cfg.matching.verify_country)
    judge = OriginJudge.create(MusicBrainzClient(fetcher), cfg.extra_jp_genres, cfg.exclude_artists)
    return Planner(Resolver(source, cfg.matching, cfg.overrides), judge, progress)


@dataclass
class App:
    out: TextIO
    err: TextIO
    library: LibraryGateway
    planner_factory: PlannerFactory
    now: Callable[[], datetime] = datetime.now

    def say(self, msg: str = "") -> None:
        print(msg, file=self.out)

    def progress(self, msg: str) -> None:
        print(msg, file=self.err, flush=True)

    # ------------------------------------------------------------ commands

    def scan(self, cfg: Config) -> int:
        entries = collect_entries(self.library.read_tracks(), cfg.fields)
        for e in entries:
            fields = ",".join(sorted(e.fields))
            self.say(f"{e.original}\t{len(e.track_ids)} tracks\t{fields}")
        self.say(f"\n{len(entries)} name(s) contain katakana.")
        return EXIT_OK

    def _propose(
        self, cfg: Config, refresh: bool, *, review: bool
    ) -> tuple[list[Proposal], list[TitleProposal]]:
        planner = self.planner_factory(cfg, refresh, self.progress)
        tracks = self.library.read_tracks()
        entries = collect_entries(tracks, cfg.fields)
        self.progress(f"{len(entries)} name(s) to look up (cached results are reused).")
        proposals = planner.plan(entries, review=review)
        titles = planner.plan_titles(tracks, proposals, cfg.fields)
        if titles:
            self.progress(f"{len(titles)} song/album title(s) proposed.")
        return proposals, titles

    def plan(self, cfg: Config, refresh: bool, out_path: Path) -> int:
        result, titles = self._propose(cfg, refresh, review=True)
        write_plan(out_path, result, titles)
        actions = [p.action for p in result] + [t.action for t in titles]
        n_apply = actions.count("apply")
        self.say(f"Wrote {out_path} ({len(actions)} rows, {n_apply} marked apply).")
        self.say("Review the 'action' and 'proposed' columns, then run:")
        self.say(f"  music-rename apply {out_path} --dry-run")
        self.say(f"  music-rename apply {out_path}")
        return EXIT_OK

    def report_apply(self, summary: ApplySummary, *, dry_run: bool) -> None:
        if dry_run:
            for c in summary.changes:
                self.say(f"{c.persistent_id}\t{c.field}\t{c.old} -> {c.new}")
            self.say(f"\n[dry-run] {len(summary.changes)} field(s) would be changed.")
            return
        if not summary.changes:
            self.say("Nothing to change.")
            return
        self.say(
            f"Changed {summary.count('done')} field(s); "
            f"conflict {summary.count('conflict')}, error {summary.count('error')}."
        )
        for r in summary.results:
            if r.status != "done":
                c = r.change
                self.say(f"  {r.status}: {c.persistent_id} {c.field} {c.old!r}: {r.message}")
        if summary.backup_path is not None:
            self.say(f"Backup: {summary.backup_path}")
            self.say(f"Undo with: music-rename undo '{summary.backup_path}'")

    def apply(self, cfg: Config, plan_path: Path, *, dry_run: bool) -> int:
        try:
            rows = read_plan(plan_path)
        except PlanError as e:
            for p in e.problems:
                print(f"error: {plan_path}: {p}", file=self.err)
            return EXIT_INPUT
        summary = apply_rows(self.library, rows, cfg.fields, cfg.backup_dir, dry_run=dry_run)
        self.report_apply(summary, dry_run=dry_run)
        return EXIT_OK

    def run_no_review(self, cfg: Config, refresh: bool, out_path: Path, *, dry_run: bool) -> int:
        proposals, titles = self._propose(cfg, refresh, review=False)
        write_plan(out_path, proposals, titles)
        self.say(f"Plan record: {out_path}")
        rows = proposals_to_rows(proposals, titles)
        summary = apply_rows(self.library, rows, cfg.fields, cfg.backup_dir, dry_run=dry_run)
        self.report_apply(summary, dry_run=dry_run)
        uncertain = uncertain_applied(proposals)
        if uncertain:
            detail = ", ".join(f"{k} {v}" for k, v in sorted(uncertain.items()))
            verb = "would be renamed" if dry_run else "were renamed"
            self.say(
                f"Note: {sum(uncertain.values())} name(s) with low/medium confidence {verb} "
                f"({detail}). Check them in {out_path}."
            )
        return EXIT_OK

    def undo(self, backup: Path, *, dry_run: bool, backup_dir: Path) -> int:
        try:
            contents = read_backup(backup)
        except OSError as e:
            print(f"error: cannot read {backup}: {e.strerror}", file=self.err)
            return EXIT_INPUT
        for p in contents.problems:
            print(f"warning: {backup}: {p}", file=self.err)
        tracks = self.library.read_tracks()
        current: dict[tuple[str, Field], str] = {}
        for t in tracks:
            for f in ALL_FIELDS:
                current[(t.persistent_id, f)] = t.get(f)
        plan = plan_undo(contents, current)
        for lc in plan.modified_since:
            c = lc.change
            self.say(f"  left as is (changed since): {c.persistent_id} {c.field} {c.new!r}")
        if dry_run:
            for c in plan.changes:
                self.say(f"{c.persistent_id}\t{c.field}\t{c.old} -> {c.new}")
            self.say(f"\n[dry-run] {len(plan.changes)} field(s) would be restored.")
            return EXIT_OK
        if not plan.changes:
            self.say("Nothing to restore.")
            return EXIT_OK
        log = BackupLog(new_backup_path(backup_dir, self.now))
        results = write_with_backup(self.library, log, plan.changes)
        done = sum(1 for r in results if r.status == "done")
        self.say(f"Restored {done} field(s); {len(results) - done} not restored.")
        self.say(f"(The undo itself is recorded in {log.path})")
        return EXIT_OK


def _default_plan_path(now: datetime) -> Path:
    return Path(f"music-rename-plan-{now.strftime('%Y%m%d-%H%M%S')}.csv")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, help="config file (default: %(default)s)")
    common.add_argument("--source", choices=SOURCE_CHOICES, help="where English names come from")
    common.add_argument("--fields", help="comma separated subset of: " + ",".join(ALL_FIELDS))
    common.add_argument("--refresh", action="store_true", help="ignore cached API responses")

    parser = argparse.ArgumentParser(
        prog="music-rename",
        description="Rename katakana artist names of non-Japanese artists in the macOS Music app.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("scan", parents=[common], help="list katakana artist names (no network)")

    p = sub.add_parser("plan", parents=[common], help="look up English names and write a CSV")
    p.add_argument("-o", "--output", type=Path, help="CSV path")

    a = sub.add_parser("apply", parents=[common], help="apply rows marked 'apply' in a CSV")
    a.add_argument("plan", type=Path)
    a.add_argument("--dry-run", action="store_true")

    r = sub.add_parser(
        "run", parents=[common], help="plan, and apply right away when review is off"
    )
    g = r.add_mutually_exclusive_group()
    g.add_argument("--review", dest="review", action="store_true", default=None)
    g.add_argument("--no-review", dest="review", action="store_false")
    r.add_argument("-o", "--output", type=Path, help="CSV path")
    r.add_argument("--dry-run", action="store_true")

    u = sub.add_parser("undo", parents=[common], help="restore values from a backup file")
    u.add_argument("backup", type=Path)
    u.add_argument("--dry-run", action="store_true")
    return parser


def _cli_overrides(ns: argparse.Namespace) -> CliOverrides:
    problems: list[str] = []
    fields: tuple[Field, ...] | None = None
    if ns.fields:
        fields = parse_fields([f.strip() for f in str(ns.fields).split(",") if f.strip()], problems)
    source: SourceChoice | None = parse_source(ns.source, problems) if ns.source else None
    if problems:
        raise ConfigError(problems)
    review = getattr(ns, "review", None)
    return CliOverrides(review=review, fields=fields, source=source)


def main(
    argv: Sequence[str] | None = None,
    *,
    library: LibraryGateway | None = None,
    planner_factory: PlannerFactory | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    now: Callable[[], datetime] = datetime.now,
) -> int:
    ns = build_parser().parse_args(argv)
    app = App(
        out=out or sys.stdout,
        err=err or sys.stderr,
        library=library or OsascriptLibrary(),
        planner_factory=planner_factory or default_planner,
        now=now,
    )
    try:
        cfg = load_config(ns.config, _cli_overrides(ns))
        cmd = ns.command
        if cmd == "scan":
            return app.scan(cfg)
        if cmd == "plan":
            return app.plan(cfg, ns.refresh, ns.output or _default_plan_path(now()))
        if cmd == "apply":
            return app.apply(cfg, ns.plan, dry_run=ns.dry_run)
        if cmd == "run":
            out_path = ns.output or _default_plan_path(now())
            if cfg.review:
                return app.plan(cfg, ns.refresh, out_path)
            return app.run_no_review(cfg, ns.refresh, out_path, dry_run=ns.dry_run)
        if cmd == "undo":
            return app.undo(ns.backup, dry_run=ns.dry_run, backup_dir=cfg.backup_dir)
    except ConfigError as e:
        for p in e.problems:
            print(f"config error: {p}", file=app.err)
        return EXIT_ENV
    except SourceConfigError as e:
        print(f"error: {e}", file=app.err)
        return EXIT_ENV
    except LibraryError as e:
        print(f"error: {e}", file=app.err)
        return EXIT_ENV
    except KeyboardInterrupt:
        print(
            "\nInterrupted. Changes written so far are in the backup file; "
            "run the same apply again to resume.",
            file=app.err,
        )
        return EXIT_INTERRUPTED
    return EXIT_INPUT


if __name__ == "__main__":
    raise SystemExit(main())
