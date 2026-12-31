from __future__ import annotations

import pytest

from music_rename.config import MatchingConfig
from music_rename.models import Confidence, OriginResult
from music_rename.origin import MusicBrainzClient, OriginJudge
from music_rename.pipeline import (
    Planner,
    Resolver,
    build_changes,
    collect_entries,
    default_action,
    resolve_entry,
    uncertain_applied,
)
from music_rename.plan_csv import PlanRow
from tests.fakes import FakeFetcher, FakeSource, cand, catalog, track


@pytest.mark.parametrize(
    ("origin", "conf", "proposed", "on", "off"),
    [
        ("foreign", "high", "Madonna", "apply", "apply"),  # D001
        ("foreign", "medium", "X", "skip", "apply"),  # D002
        ("foreign", "low", "Minotaur", "skip", "apply"),  # D003
        ("unknown", "high", "X", "apply", "apply"),  # D004
        ("jp", "high", "Spitz", "skip", "skip"),  # D005
        ("foreign", "none", None, "skip", "skip"),  # D006
        ("foreign", "high", "マドンナ", "skip", "skip"),  # D007 (same as original)
        ("foreign", "none", "マドンナ & X", "skip", "skip"),  # D010 partial result
    ],
)
def test_default_action(
    origin: str, conf: Confidence, proposed: str | None, on: str, off: str
) -> None:
    assert default_action(origin, conf, proposed, "マドンナ", review=True) == on
    assert default_action(origin, conf, proposed, "マドンナ", review=False) == off


def resolver(src: FakeSource, **overrides: str) -> Resolver:
    return Resolver(src, MatchingConfig(), dict(overrides))


def test_collect_entries_groups_fields_and_excludes_various() -> None:  # D011, D012
    tracks = [
        track("1", "マドンナ", "マドンナ", album="Madonna"),
        track("2", "マドンナ", "Various Artists", album="Hits 1984"),
        track("3", "Madonna", "Madonna"),
    ]
    entries = collect_entries(tracks, ("artist", "album_artist"))
    assert len(entries) == 1
    e = entries[0]
    assert e.fields == {"artist", "album_artist"}
    assert e.track_ids == ("1", "2")
    assert e.albums == {"Madonna"}


def test_whole_name_high_is_not_split() -> None:  # D008
    src = FakeSource(
        artists={"サイモン&ガーファンクル": [cand("Simon & Garfunkel", "1")]},
        catalogs={"1": catalog(["Bookends"])},
    )
    e = collect_entries([track("1", "サイモン&ガーファンクル", album="Bookends")], ("artist",))[0]
    r = resolve_entry(resolver(src), e)
    assert r.proposed == "Simon & Garfunkel"
    assert r.confidence == "high"
    assert src.searches == ["サイモン&ガーファンクル"]


def test_collab_is_split_and_joined() -> None:  # D009
    src = FakeSource(
        artists={
            # the whole string finds only Elton John: must NOT become "Elton John"
            "エルトン・ジョン & キキ・ディー": [cand("Elton John", "1")],
            "エルトン・ジョン": [cand("Elton John", "1")],
            "キキ・ディー": [cand("Kiki Dee", "2")],
        },
        catalogs={"1": catalog(["Diamonds"]), "2": catalog([], ["Song A"])},
    )
    e = collect_entries(
        [track("1", "エルトン・ジョン & キキ・ディー", name="Song A", album="Diamonds (Deluxe)")],
        ("artist",),
    )[0]
    r = resolve_entry(resolver(src), e)
    assert r.proposed == "Elton John & Kiki Dee"
    assert r.confidence == "medium"  # min of high (Elton) and medium (Kiki: 1 title)


def test_collab_part_without_candidate() -> None:  # D010
    src = FakeSource(artists={"マドンナ": [cand("Madonna", "1")]}, catalogs={"1": catalog(["M"])})
    e = collect_entries([track("1", "マドンナ & ナゾノヒト", album="M")], ("artist",))[0]
    r = resolve_entry(resolver(src), e)
    assert r.proposed == "Madonna & ナゾノヒト"
    assert r.confidence == "none"
    assert any("ナゾノヒト" in n for n in r.notes)


def test_collab_keeps_non_katakana_part() -> None:
    src = FakeSource(
        artists={"ハイスタ": [cand("Hi-STANDARD", "1")]}, catalogs={"1": catalog(["A"])}
    )
    e = collect_entries([track("1", "Ken Yokoyama & ハイスタ", album="A")], ("artist",))[0]
    assert resolve_entry(resolver(src), e).proposed == "Ken Yokoyama & Hi-STANDARD"


def test_override_skips_api() -> None:  # M010
    src = FakeSource()
    e = collect_entries([track("1", "ジョーイ・バッドアス")], ("artist",))[0]
    r = resolve_entry(resolver(src, **{"ジョーイ・バッドアス": "Joey Bada$$"}), e)
    assert (r.proposed, r.confidence) == ("Joey Bada$$", "high")
    assert src.searches == []


def test_best_of_several_candidates() -> None:  # M007
    src = FakeSource(
        artists={
            "テレヴィジョン": [cand("Television Personalities", "1"), cand("Television", "2")]
        },
        catalogs={"1": catalog(["Other"]), "2": catalog(["Marquee Moon"])},
    )
    e = collect_entries([track("1", "テレヴィジョン", album="Marquee Moon")], ("artist",))[0]
    r = resolve_entry(resolver(src), e)
    assert (r.proposed, r.confidence) == ("Television", "high")


def test_search_failure_is_none() -> None:
    src = FakeSource(fail_search={"マドンナ"})
    e = collect_entries([track("1", "マドンナ")], ("artist",))[0]
    r = resolve_entry(resolver(src), e)
    assert r.confidence == "none"
    assert "search failed" in r.notes[0]


class StubJudge(OriginJudge):
    def __init__(self, table: dict[str, str]) -> None:
        super().__init__(None, frozenset(), frozenset({"excluded"}))
        self.table = table

    def judge(self, name: str, genres: object, english: str | None = None) -> OriginResult:
        o = self.table.get(name, "foreign")
        return OriginResult(o, f"stub {o}")  # type: ignore[arg-type]


def test_collab_with_japanese_part_is_jp() -> None:  # O011
    src = FakeSource(
        artists={"エルトン・ジョン": [cand("Elton John", "1")], "スピッツ": [cand("Spitz", "2")]},
        catalogs={"1": catalog(["A"]), "2": catalog(["A"])},
    )
    e = collect_entries([track("1", "エルトン・ジョン & スピッツ", album="A")], ("artist",))
    p = Planner(resolver(src), StubJudge({"スピッツ": "jp"})).plan(e, review=False)[0]
    assert p.origin == "jp"
    assert p.action == "skip"


def test_kanji_names_skip_network() -> None:
    src = FakeSource()
    e = collect_entries([track("1", "阿佐ヶ谷ロマンティクス")], ("artist",))
    p = Planner(resolver(src), StubJudge({})).plan(e, review=False)[0]
    assert (p.origin, p.action) == ("jp", "skip")
    assert src.searches == []


def test_uncertain_count() -> None:  # D013
    src = FakeSource(
        artists={"ア": [cand("A", "1")], "イ": [cand("I", "2")], "ウ": [cand("U", "3")]},
        catalogs={"1": catalog(["x"]), "2": catalog(["y"], ["t"]), "3": catalog(["z"])},
    )
    tracks = [
        track("1", "ア", album="x"),  # high
        track("2", "イ", album="q", name="t"),  # medium
        track("3", "ウ", album="nope"),  # low
    ]
    ps = Planner(resolver(src), StubJudge({})).plan(
        collect_entries(tracks, ("artist",)), review=False
    )
    assert uncertain_applied(ps) == {"medium": 1, "low": 1}


def test_build_changes_respects_fields_and_current_values() -> None:
    rows = [
        PlanRow(2, "apply", "マドンナ", "Madonna", ("artist",)),
        PlanRow(3, "skip", "スピッツ", "Spitz", ("artist", "album_artist")),
    ]
    tracks = [track("1", "マドンナ", "マドンナ"), track("2", "スピッツ", "スピッツ")]
    changes = build_changes(rows, tracks, ("artist", "album_artist"))
    assert [(c.persistent_id, c.field, c.new) for c in changes] == [("1", "artist", "Madonna")]


def test_collab_tie_prefers_catalog_spelling() -> None:
    # real case: parts gave "Wayne Fontana&Wayne Fontana & The Mindbenders"
    src = FakeSource(
        artists={
            "ウェイン・フォンタナ&ザ・マインドベンダーズ": [
                cand("Wayne Fontana & The Mindbenders", "1")
            ],
            "ウェイン・フォンタナ": [cand("Wayne Fontana", "2")],
            "ザ・マインドベンダーズ": [cand("Wayne Fontana & The Mindbenders", "1")],
        },
    )
    e = collect_entries(
        [track("1", "ウェイン・フォンタナ&ザ・マインドベンダーズ", "Various Artists")], ("artist",)
    )[0]
    assert resolve_entry(resolver(src), e).proposed == "Wayne Fontana & The Mindbenders"


def test_secondary_collaborator_is_not_judged_by_lead_albums() -> None:
    # real case: "エルトン・ジョン & リアン・ライムス" was low because Diamonds is Elton's album
    src = FakeSource(
        artists={
            "エルトン・ジョン": [cand("Elton John", "1")],
            "リアン・ライムス": [cand("LeAnn Rimes", "2")],
        },
        catalogs={"1": catalog(["Diamonds"]), "2": catalog(["Blue"])},
    )
    e = collect_entries(
        [track("1", "エルトン・ジョン & リアン・ライムス", album="Diamonds")], ("artist",)
    )[0]
    r = resolve_entry(resolver(src), e)
    assert (r.proposed, r.confidence) == ("Elton John & LeAnn Rimes", "medium")


def test_catalog_without_english_name_is_jp() -> None:
    # real case: カルデラビスタ / メシア The Fly came back in katakana
    src = FakeSource(artists={"カルデラビスタ": [cand("カルデラビスタ", "1")]})
    e = collect_entries([track("1", "カルデラビスタ")], ("artist",))
    p = Planner(resolver(src), StubJudge({})).plan(e, review=False)[0]
    assert (p.origin, p.action) == ("jp", "skip")


def test_failed_country_lookup_is_never_applied_by_default() -> None:
    """サンボマスター was preselected for renaming while MusicBrainz was refusing requests."""
    src = FakeSource(
        artists={"サンボマスター": [cand("Sambomaster", "1")]}, catalogs={"1": catalog(["A"])}
    )
    e = collect_entries([track("1", "サンボマスター", album="A")], ("artist",))
    judge = OriginJudge.create(MusicBrainzClient(FakeFetcher()))  # every request fails
    p = Planner(resolver(src), judge).plan(e, review=False)[0]
    assert (p.proposed, p.confidence) == ("Sambomaster", "high")
    assert (p.origin, p.action, p.lookup_failed) == ("unknown", "skip", True)


@pytest.mark.parametrize(("review", "action"), [(True, "skip"), (False, "apply")])
def test_unlisted_artist_needs_review(review: bool, action: str) -> None:
    """チプルソ (a Japanese rapper): not in MusicBrainz, no Japanese genre."""
    src = FakeSource(artists={"チプルソ": [cand("Tipleso", "1")]}, catalogs={"1": catalog(["A"])})
    e = collect_entries([track("1", "チプルソ", album="A")], ("artist",))
    fetcher = FakeFetcher()
    client = MusicBrainzClient(fetcher)
    for name in ("チプルソ", "Tipleso"):
        fetcher.responses[client.query_url(name)] = {"artists": []}
    p = Planner(resolver(src), OriginJudge.create(client)).plan(e, review=review)[0]
    assert (p.origin, p.weak_origin, p.action) == ("foreign", True, action)
