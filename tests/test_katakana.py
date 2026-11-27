from __future__ import annotations

import pytest

from music_rename.katakana import has_japanese_script, has_katakana, normalize, split_collab


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("マドンナ", True),  # K001
        ("Madonna", False),  # K002
        ("米津玄師", False),  # K003
        ("あいみょん", False),  # K003
        ("Ken Yokoyama & ハイスタ", True),  # K004
        ("ﾏﾄﾞﾝﾅ", True),  # K005
        ("・", False),  # K006
        ("ー", False),  # K006
        ("A・B", False),  # K006
        ("", False),  # K101
        ("   ", False),  # K101
    ],
)
def test_has_katakana(value: str, expected: bool) -> None:
    assert has_katakana(value) is expected


def test_normalize_halfwidth() -> None:  # K005
    assert normalize("ﾏﾄﾞﾝﾅ") == "マドンナ"


@pytest.mark.parametrize(
    ("value", "names", "seps"),
    [
        ("エルトン・ジョン & キキ・ディー", ("エルトン・ジョン", "キキ・ディー"), (" & ",)),  # K007
        (
            "ウェイン・フォンタナ&ザ・マインドベンダーズ",
            ("ウェイン・フォンタナ", "ザ・マインドベンダーズ"),
            ("&",),
        ),  # K008
        ("A feat. ビー", ("A", "ビー"), (" feat. ",)),  # K009
        ("ア＆イ、ウ", ("ア", "イ", "ウ"), ("＆", "、")),  # K010
        ("Rex Orange County", ("Rex Orange County",), ()),  # K012
        ("Dexys x", ("Dexys x",), ()),
        ("ア x イ", ("ア", "イ"), (" x ",)),
        ("ア with イ", ("ア", "イ"), (" with ",)),
        ("マドンナ", ("マドンナ",), ()),
    ],
)
def test_split_collab(value: str, names: tuple[str, ...], seps: tuple[str, ...]) -> None:
    s = split_collab(value)
    assert s.names == names
    assert s.separators == seps
    assert s.join() == value  # K011


@pytest.mark.parametrize(
    "value",
    ["& マドンナ", "マドンナ &", "ア && イ", "", "  ", "&", " & & "],  # K101-K103
)
def test_split_edge_cases_round_trip_without_empty_names(value: str) -> None:
    s = split_collab(value)
    assert s.join() == value
    if value.strip(" &"):
        assert all(n.strip(" &") for n in s.names)


def test_split_doubled_separator() -> None:  # K103
    s = split_collab("ア && イ")
    assert s.names == ("ア", "イ")


def test_join_with_replacement_names() -> None:
    s = split_collab("エルトン・ジョン & キキ・ディー")
    assert s.join(["Elton John", "Kiki Dee"]) == "Elton John & Kiki Dee"
    with pytest.raises(ValueError, match="number of names"):
        s.join(["only one"])


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("阿佐ヶ谷ロマンティクス", True),
        ("雨のパレード", True),
        ("マドンナ", False),
        ("スガ シカオ", False),
    ],
)
def test_has_japanese_script(value: str, expected: bool) -> None:
    assert has_japanese_script(value) is expected
