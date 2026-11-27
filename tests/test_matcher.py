from __future__ import annotations

import pytest

from music_rename.config import MatchingConfig
from music_rename.matcher import normalize_title, score
from tests.fakes import catalog

CFG = MatchingConfig()


def test_album_match_after_suffix_removal_is_high() -> None:  # M001
    s = score(["Diamonds (Deluxe)"], [], catalog(["Diamonds"]), CFG, top_candidate=False)
    assert s.confidence == "high"
    assert s.album_hits == 1


def test_two_title_matches_is_high() -> None:  # M002
    s = score(
        ["Other"],
        ["Your Song", "Rocket Man"],
        catalog(["X"], ["Your Song", "Rocket Man"]),
        CFG,
        top_candidate=False,
    )
    assert s.confidence == "high"


def test_one_title_match_is_medium() -> None:  # M003
    s = score(["Other"], ["Your Song"], catalog(["X"], ["Your Song"]), CFG, top_candidate=False)
    assert s.confidence == "medium"


def test_compilation_only_top_candidate_is_medium() -> None:  # M004
    s = score([], ["Unknown"], catalog(["X"], ["Y"]), CFG, top_candidate=True)
    assert s.confidence == "medium"


def test_compilation_only_lower_ranked_candidate_is_low() -> None:
    s = score([], ["Unknown"], catalog(["X"], ["Y"]), CFG, top_candidate=False)
    assert s.confidence == "low"


def test_no_overlap_is_low() -> None:  # M005
    s = score(["アルバムB"], ["曲B"], catalog(["Minotaur EP"], ["Bull"]), CFG, top_candidate=True)
    assert s.confidence == "low"


@pytest.mark.parametrize(
    "title",
    ["X - Single", "X - EP", "X [Remastered]", "X (2011 Remaster)", "x", "X（Deluxe）"],
)
def test_suffixes_are_removed(title: str) -> None:  # M008
    assert normalize_title(title) == "x"


def test_case_and_fullwidth() -> None:  # M009
    assert normalize_title("ＡＬＬ-AMERIKKKAN BADA$$") == normalize_title("All-Amerikkkan Bada$$")


def test_threshold_from_config() -> None:  # M011
    cfg = MatchingConfig(album_min=2, title_min=2)
    s = score(["Diamonds"], [], catalog(["Diamonds"]), cfg, top_candidate=False)
    assert s.confidence == "medium"


def test_title_that_normalizes_to_empty_never_matches() -> None:  # M201
    assert normalize_title("(Deluxe)") == ""
    s = score(["(Deluxe)"], [], catalog(["[Deluxe]"]), CFG, top_candidate=False)
    assert s.album_hits == 0


def test_zero_thresholds_are_treated_as_one() -> None:
    cfg = MatchingConfig(album_min=0, title_min=0)
    s = score(["A"], ["B"], catalog(["C"], ["D"]), cfg, top_candidate=False)
    assert s.confidence == "low"


def test_secondary_collaborator_album_match_still_high() -> None:
    s = score(
        ["Heroes & Villains"],
        [],
        catalog(["Heroes & Villains"]),
        CFG,
        top_candidate=False,
        albums_are_own=False,
    )
    assert s.confidence == "high"


def test_secondary_collaborator_mismatch_is_medium_for_top_candidate() -> None:
    s = score(["Diamonds"], [], catalog(["Blue"]), CFG, top_candidate=True, albums_are_own=False)
    assert s.confidence == "medium"
