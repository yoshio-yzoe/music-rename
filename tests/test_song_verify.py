"""Confirming "medium" proposals through a library song (V001-V007, V101-V103, S010)."""

from __future__ import annotations

import urllib.parse

import pytest

from music_rename.config import MatchingConfig
from music_rename.models import Confidence, NameEntry
from music_rename.pipeline import EntryResolution, Resolver, confirm_by_song
from music_rename.sources.base import SongVerifier, SourceError
from music_rename.sources.itunes import ITunesSource
from tests.fakes import FakeFetcher, FakeSource, FakeVerifyingSource


def entry(original: str, *titles: str) -> NameEntry:
    return NameEntry(
        original=original,
        fields=frozenset({"artist"}),
        track_ids=("1",),
        albums=frozenset(),
        titles=frozenset(titles),
        genres=frozenset(),
    )


def res(proposed: str | None, confidence: Confidence = "medium") -> EntryResolution:
    return EntryResolution(proposed, confidence, (), ())


def check(
    src: FakeSource, e: NameEntry, r: EntryResolution, *, verify_titles: int = 2
) -> EntryResolution:
    return confirm_by_song(Resolver(src, MatchingConfig(verify_titles=verify_titles)), e, r)


def test_credit_matches_proposal() -> None:  # V001
    src = FakeVerifyingSource(credits={("ロッド・スチュワート", "Maggie May"): ["Rod Stewart"]})
    out = check(src, entry("ロッド・スチュワート", "Maggie May"), res("Rod Stewart"))
    assert out.confidence == "high"
    assert out.proposed == "Rod Stewart"
    assert "confirmed by song: Maggie May" in out.notes


def test_collaboration_credit_matches() -> None:  # V002
    src = FakeVerifyingSource(credits={("Polo G & オフセット", "G63"): ["polo g & offset"]})
    out = check(src, entry("Polo G & オフセット", "G63"), res("Polo G & Offset"))
    assert out.confidence == "high"


def test_different_credit_stays_medium() -> None:  # V003
    original = "ジョン・メイオール&ザ・ブルースブレイカーズ"
    src = FakeVerifyingSource(
        credits={(original, "All Your Love"): ["John Mayall & The Bluesbreakers & Eric Clapton"]}
    )
    out = check(src, entry(original, "All Your Love"), res("John Mayall & The Bluesbreakers"))
    assert out.confidence == "medium"
    assert out.notes == ()


def test_second_title_matches_and_stops() -> None:  # V004
    src = FakeVerifyingSource(credits={("ビング・クロスビー", "B"): ["Bing Crosby"]})
    out = check(
        src,
        entry("ビング・クロスビー", "A", "B", "C"),
        res("Bing Crosby"),
        verify_titles=3,
    )
    assert out.confidence == "high"
    assert src.song_checks == [("ビング・クロスビー", "A"), ("ビング・クロスビー", "B")]


def test_titles_are_limited_by_config() -> None:
    src = FakeVerifyingSource(credits={("X", "C"): ["Ex"]})
    out = check(src, entry("X", "A", "B", "C"), res("Ex"))  # default verify_titles = 2
    assert out.confidence == "medium"
    assert len(src.song_checks) == 2


@pytest.mark.parametrize("confidence", ["high", "low", "none"])
def test_only_medium_is_checked(confidence: Confidence) -> None:  # V005 (single names)
    src = FakeVerifyingSource(credits={("X", "A"): ["Ex"]})
    out = check(src, entry("X", "A"), res("Ex", confidence))
    assert out.confidence == confidence
    assert src.song_checks == []


ALL_STARS = "ルイ・アームストロング&オールスターズ"


@pytest.mark.parametrize("confidence", ["low", "none"])
def test_weak_collaboration_takes_song_credit(confidence: Confidence) -> None:  # V008
    src = FakeVerifyingSource(
        credits={(ALL_STARS, "Cabaret"): ["Louis Armstrong and His All Stars"]}
    )
    out = check(
        src, entry(ALL_STARS, "Cabaret"), res("Louis Armstrong&Southern All Stars", confidence)
    )
    assert (out.proposed, out.confidence) == ("Louis Armstrong and His All Stars", "high")
    assert out.notes == ("from song credit: Cabaret",)
    assert [p.name for p in out.parts] == [ALL_STARS]


def test_credit_with_extra_names_is_not_taken() -> None:  # V009
    original = "ジョン・メイオール&ザ・ブルースブレイカーズ"
    src = FakeVerifyingSource(
        credits={(original, "A"): ["John Mayall & The Bluesbreakers & Eric Clapton"]}
    )
    out = check(src, entry(original, "A"), res(None, "none"))
    assert (out.proposed, out.confidence) == (None, "none")


def test_conflicting_credits_are_not_taken() -> None:  # V010
    src = FakeVerifyingSource(credits={("A&B", "T"): ["A & B", "A and B"]})
    out = check(src, entry("A&B", "T"), res(None, "low"))
    assert out.confidence == "low"


def test_no_proposal_is_not_checked() -> None:
    src = FakeVerifyingSource()
    assert check(src, entry("X", "A"), res(None)).confidence == "medium"
    assert src.song_checks == []


def test_disabled_by_config() -> None:  # V006
    src = FakeVerifyingSource(credits={("X", "A"): ["Ex"]})
    out = check(src, entry("X", "A"), res("Ex"), verify_titles=0)
    assert out.confidence == "medium"
    assert src.song_checks == []


def test_source_without_verifier() -> None:  # V007
    src = FakeSource()
    assert not isinstance(src, SongVerifier)
    assert check(src, entry("X", "A"), res("Ex")).confidence == "medium"


def test_failure_keeps_medium_with_note() -> None:  # V101
    src = FakeVerifyingSource(credits={("X", "A"): SourceError("boom")})
    out = check(src, entry("X", "A"), res("Ex"))
    assert out.confidence == "medium"
    assert out.notes == ("song check failed: boom",)


# ------------------------------------------------------------ iTunes implementation


def song(track_id: int, title: str, artist: str) -> dict[str, object]:
    return {"wrapperType": "track", "trackId": track_id, "trackName": title, "artistName": artist}


def test_song_urls() -> None:  # S010
    src = ITunesSource(FakeFetcher())
    q = urllib.parse.parse_qs(
        urllib.parse.urlsplit(src.song_search_url("ロッド・スチュワート", "Maggie May")).query
    )
    assert q["term"] == ["Maggie May ロッド・スチュワート"]
    assert q["country"] == ["jp"]
    assert q["entity"] == ["song"]
    lq = urllib.parse.parse_qs(urllib.parse.urlsplit(src.track_lookup_url(["1", "2"])).query)
    assert lq["id"] == ["1,2"]
    assert lq["country"] == ["us"]
    gb = ITunesSource(FakeFetcher(), verify_country="gb").track_lookup_url(["1"])
    assert "country=gb" in gb


def test_itunes_credited_names() -> None:  # V001 via iTunes
    f = FakeFetcher()
    src = ITunesSource(f)
    f.responses[src.song_search_url("ロッド・スチュワート", "Maggie May")] = {
        "results": [
            song(1, "Maggie May", "ロッド・スチュワート"),
            song(2, "Reason to Believe", "ロッド・スチュワート"),  # title differs
            song(3, "Maggie May", "別の人"),  # V102: other artist
            song(1, "Maggie May", "ロッド・スチュワート"),  # duplicate id
        ]
    }
    f.responses[src.track_lookup_url(["1"])] = {"results": [song(1, "Maggie May", "Rod Stewart")]}
    assert src.credited_names("ロッド・スチュワート", "Maggie May") == ["Rod Stewart"]


def test_itunes_other_artist_only_skips_lookup() -> None:  # V102
    f = FakeFetcher()
    src = ITunesSource(f)
    f.responses[src.song_search_url("X", "A")] = {"results": [song(1, "A", "Y")]}
    assert src.credited_names("X", "A") == []
    assert len(f.calls) == 1


def test_itunes_not_in_us_store() -> None:  # V103
    f = FakeFetcher()
    src = ITunesSource(f)
    f.responses[src.song_search_url("X", "A")] = {"results": [song(1, "A", "X")]}
    f.responses[src.track_lookup_url(["1"])] = {"resultCount": 0, "results": []}
    assert src.credited_names("X", "A") == []


def test_itunes_lookup_is_capped() -> None:
    f = FakeFetcher()
    src = ITunesSource(f, max_verify_tracks=2)
    f.responses[src.song_search_url("X", "A")] = {"results": [song(i, "A", "X") for i in range(5)]}
    f.responses[src.track_lookup_url(["0", "1"])] = {"results": []}
    src.credited_names("X", "A")
    assert f.calls[-1] == src.track_lookup_url(["0", "1"])


def test_itunes_empty_title() -> None:
    f = FakeFetcher()
    assert ITunesSource(f).credited_names("X", "(Live)") == []
    assert f.calls == []


def test_itunes_http_error_is_source_error() -> None:  # V101 via iTunes
    with pytest.raises(SourceError):
        ITunesSource(FakeFetcher()).credited_names("X", "A")  # fake returns 404
