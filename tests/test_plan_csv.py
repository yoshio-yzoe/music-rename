from __future__ import annotations

from pathlib import Path

import pytest

from music_rename.models import NameEntry, Proposal
from music_rename.plan_csv import COLUMNS, PlanError, parse_plan, read_plan, write_plan


def proposal(original: str, proposed: str | None, action: str = "apply") -> Proposal:
    entry = NameEntry(
        original, frozenset({"artist"}), ("A", "B"), frozenset({"Alb"}), frozenset(), frozenset()
    )
    return Proposal(
        entry,
        proposed,
        "high",
        "foreign",
        "MusicBrainz: X (US)",
        "apply" if action == "apply" else "skip",
        "itunes",
        "https://x",
    )


HEADER = ",".join(COLUMNS)


def test_round_trip(tmp_path: Path) -> None:  # P001, P005
    p = tmp_path / "plan.csv"
    write_plan(p, [proposal("タイラー", "Tyler, The Creator"), proposal("スピッツ", None, "skip")])
    rows = read_plan(p)
    assert [(r.action, r.original, r.proposed) for r in rows] == [
        ("apply", "タイラー", "Tyler, The Creator"),
        ("skip", "スピッツ", ""),
    ]
    assert rows[0].fields == ("artist",)


def test_bom(tmp_path: Path) -> None:  # P002
    p = tmp_path / "plan.csv"
    write_plan(p, [proposal("ア", "A")])
    assert p.read_bytes()[:3] == b"\xef\xbb\xbf"


def test_without_bom() -> None:  # P003
    rows = parse_plan("action,original,proposed\napply,マドンナ,Madonna\n")
    assert rows[0].proposed == "Madonna"
    assert rows[0].fields == ("artist", "album_artist")


def test_reordered_columns() -> None:  # P004
    rows = parse_plan("proposed,original,action\nMadonna,マドンナ,apply\n")
    assert rows[0].original == "マドンナ"


def test_missing_column() -> None:  # P101
    with pytest.raises(PlanError, match="proposed"):
        parse_plan("action,original\napply,マドンナ\n")


def test_errors_are_collected() -> None:  # P102, P103, P104, P105
    text = "action,original,proposed\nyes,ア,A\napply,イ,\nskip,ウ,\nskip,ウ,\n"
    with pytest.raises(PlanError) as ei:
        parse_plan(text)
    problems = ei.value.problems
    assert len(problems) == 3
    assert problems[0].startswith("line 2")
    assert "line 3" in problems[1]
    assert "duplicate" in problems[2]


def test_formula_values_kept_with_note(tmp_path: Path) -> None:  # P106
    p = tmp_path / "plan.csv"
    write_plan(p, [proposal("ア", "=HYPERLINK(1)")])
    text = p.read_text(encoding="utf-8-sig")
    assert "=HYPERLINK(1)" in text
    assert "formula" in text
    assert read_plan(p)[0].proposed == "=HYPERLINK(1)"


def test_header_only() -> None:  # P201
    assert parse_plan(HEADER + "\n") == []


def test_action_whitespace_and_case() -> None:  # P202
    assert parse_plan("action,original,proposed\n Apply ,ア,A\n")[0].action == "apply"


def test_bad_fields_value() -> None:
    with pytest.raises(PlanError, match="fields"):
        parse_plan("action,original,proposed,fields\napply,ア,A,title\n")


def test_not_utf8(tmp_path: Path) -> None:
    p = tmp_path / "plan.csv"
    p.write_bytes("action,original,proposed\napply,ア,A\n".encode("shift_jis"))
    with pytest.raises(PlanError, match="UTF-8"):
        read_plan(p)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(PlanError):
        read_plan(tmp_path / "nope.csv")


def test_large_csv_is_validated() -> None:  # SEC104
    lines = ["action,original,proposed"] + [f"skip,名前{i},X" for i in range(100_000)]
    assert len(parse_plan("\n".join(lines))) == 100_000
