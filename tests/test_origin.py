from __future__ import annotations

from music_rename.http import HttpError
from music_rename.origin import MusicBrainzClient, OriginJudge, load_default_jp_genres
from tests.fakes import FakeFetcher


def mb_response(*artists: dict[str, object]) -> dict[str, object]:
    return {"artists": list(artists)}


def make(responses: dict[str, object], **kw: object) -> tuple[OriginJudge, FakeFetcher]:
    fetcher = FakeFetcher()
    client = MusicBrainzClient(fetcher)
    for name, data in responses.items():
        fetcher.responses[client.query_url(name)] = data
    extra = kw.get("extra", ())
    exclude = kw.get("exclude", ())
    assert isinstance(extra, tuple)
    assert isinstance(exclude, tuple)
    return OriginJudge.create(client, extra, exclude), fetcher


JP = {"name": "スピッツ", "score": 100, "country": "JP"}
US = {"name": "X", "score": 100, "country": "US"}
NONE = mb_response()


def test_default_genres_loaded() -> None:
    assert "J-Pop" in load_default_jp_genres()


def test_mb_jp() -> None:  # O001
    j, _ = make({"スピッツ": mb_response(JP)})
    assert j.judge("スピッツ", ["J-Pop"]).origin == "jp"


def test_mb_jp_non_japanese_genre() -> None:  # O002
    j, _ = make({"ヨルシカ": mb_response({**JP, "name": "ヨルシカ"})})
    assert j.judge("ヨルシカ", ["Alternative"]).origin == "jp"


def test_mb_foreign() -> None:  # O003
    j, _ = make({"X": mb_response(US)})
    assert j.judge("X", ["Pop"]).origin == "foreign"


def test_mb_foreign_but_japanese_genre_is_unknown() -> None:  # O004
    j, _ = make({"X": mb_response(US)})
    assert j.judge("X", ["J-Pop"]).origin == "unknown"


def test_no_mb_and_japanese_genre() -> None:  # O005
    j, _ = make({"X": NONE})
    assert j.judge("X", ["j-pop"]).origin == "jp"


def test_no_mb_and_other_genre_is_weak_foreign() -> None:  # O006
    j, _ = make({"マドンナ": NONE})
    r = j.judge("マドンナ", ["Pop"])
    assert r.origin == "foreign"
    assert "weak" in r.reason


def test_low_score_ignored() -> None:  # O007
    j, _ = make({"X": mb_response({**JP, "name": "X", "score": 70})})
    assert j.judge("X", ["Rock"]).origin == "foreign"


def test_area_japan() -> None:  # O008
    j, _ = make({"X": mb_response({"name": "X", "score": 95, "area": {"name": "Japan"}})})
    assert j.judge("X", ["Rock"]).origin == "jp"


def test_exclude_skips_network() -> None:  # O009
    j, f = make({}, exclude=("マドンナ",))
    assert j.judge("マドンナ", ["Pop"]).origin == "jp"
    assert f.calls == []


def test_extra_genres() -> None:  # O010
    j, _ = make({"X": NONE}, extra=("Visual Kei",))
    assert j.judge("X", ["visual kei"]).origin == "jp"


def test_mb_failure_is_not_evidence_of_a_foreign_artist() -> None:  # O101
    j, _ = make({"X": HttpError("u", 503, "HTTP error"), "Y": HttpError("u", 503, "HTTP error")})
    r = j.judge("X", ["Rock"])
    assert (r.origin, r.failed) == ("unknown", True)
    assert "unavailable" in r.reason
    assert j.judge("Y", ["J-Pop"]).origin == "jp"


def test_query_escapes_lucene_specials() -> None:
    url = MusicBrainzClient(FakeFetcher()).query_url('A"B')
    assert "%5C%22" in url  # backslash-escaped quote


def test_disabled_musicbrainz() -> None:
    j = OriginJudge.create(None)
    assert j.judge("X", ["Pop"]).origin == "foreign"


def test_fuzzy_musicbrainz_hit_is_ignored() -> None:
    # real case: "ガンナ" (Gunna) returned 桐島カンナ (JP) with score 100
    hit = {
        "name": "桐島カンナ",
        "score": 100,
        "country": "JP",
        "aliases": [{"name": "桐島 カンナ"}],
    }
    j, _ = make({"ガンナ": mb_response(hit)})
    assert j.judge("ガンナ", ["Hip-Hop/Rap"]).origin == "foreign"


def test_alias_match_counts() -> None:
    hit = {
        "name": "The Drifters",
        "score": 100,
        "country": "JP",
        "aliases": [{"name": "ザ・ドリフターズ"}],
    }
    j, _ = make({"ザ ドリフターズ": mb_response(hit)})
    assert j.judge("ザ ドリフターズ", ["Pop"]).origin == "jp"


def test_area_city_is_walked_up_to_the_country() -> None:  # O012: MSC (Shinjuku) is Japanese
    j, f = make(
        {
            "MSC": mb_response(
                {"name": "My Secret Circus", "score": 100, "aliases": [{"name": "MSC"}]},
                {"name": "MSC", "score": 94, "area": {"id": "shinjuku", "type": "City"}},
                {"name": "MSC", "score": 93, "country": "US"},
            )
        }
    )
    mb = j.musicbrainz
    assert mb is not None
    f.responses[mb.area_url("shinjuku")] = {
        "type": "City",
        "relations": [
            {"type": "part of", "direction": "forward", "area": {"id": "x", "name": "District"}},
            {"type": "part of", "direction": "backward", "area": {"id": "tokyo"}},
        ],
    }
    f.responses[mb.area_url("tokyo")] = {
        "type": "Subdivision",
        "relations": [{"type": "part of", "direction": "backward", "area": {"id": "jp"}}],
    }
    f.responses[mb.area_url("jp")] = {"type": "Country", "iso-3166-1-codes": ["JP"]}
    assert mb.area_country({"id": "shinjuku", "type": "City"}) == "JP"
    assert j.confirmed_foreign("MSC", []).origin == "jp"


def test_area_lookup_failure_is_unknown() -> None:
    j, _ = make({"X": mb_response({"name": "X", "score": 100, "area": {"id": "nowhere"}})})
    assert j.musicbrainz is not None
    assert j.musicbrainz.lookup("X").country == "error"
    assert j.confirmed_foreign("X", []).origin == "unknown"


def test_strict_foreign_namesakes_stay_foreign() -> None:
    j, _ = make(
        {
            "Rush": mb_response(
                {"name": "Rush", "score": 100, "country": "CA"},
                {"name": "Rush", "score": 95, "country": "GB"},
            )
        }
    )
    assert j.confirmed_foreign("Rush", ["Rock"]).origin == "foreign"


BUSY = HttpError("u", 503, "HTTP error")


def test_english_name_is_asked_when_katakana_gives_no_answer() -> None:
    """オリヴィア・ディーン: busy or unlisted in katakana, listed as Olivia Dean (GB)."""
    dean = mb_response({"name": "Olivia Dean", "score": 100, "country": "GB"})
    for first in (NONE, BUSY):
        j, _ = make({"オリヴィア・ディーン": first, "Olivia Dean": dean})
        r = j.judge("オリヴィア・ディーン", ["Pop"], "Olivia Dean")
        assert (r.origin, r.weak, r.failed) == ("foreign", False, False)


def test_english_name_can_reveal_a_japanese_act() -> None:
    act = {"name": "サンボマスター", "sort-name": "Sambomaster", "score": 100, "country": "JP"}
    j, _ = make({"サンボマスター": BUSY, "Sambomaster": mb_response(act)})
    assert j.judge("サンボマスター", ["Rock"], "Sambomaster").origin == "jp"


def test_no_answer_for_either_name() -> None:
    j, _ = make({"X": BUSY, "Y": NONE, "Ex": NONE, "Why": BUSY})
    assert j.judge("X", ["Rock"], "Ex").failed
    assert j.judge("Y", ["Rock"], "Why").failed
    assert j.judge("Y", ["Rock"], "Ex").weak
