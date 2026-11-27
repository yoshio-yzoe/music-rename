"""Katakana detection, normalization and collaboration splitting."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Katakana letters (excludes the middle dot U+30FB and the prolonged sound mark U+30FC,
# which also appear in otherwise non-katakana names).
_KATAKANA_LETTER = re.compile(r"[ァ-ヺヽ-ヿㇰ-ㇿ]")

# Collaboration separators. Spaced variants first so that " & " is captured with its spaces.
# Word separators (feat., with, x) require surrounding whitespace so "Rex" or "Dexys" never split.
_SEPARATOR = re.compile(
    r"(\s+(?:feat\.|ft\.|featuring|with|x|×)\s+"
    r"|\s*[&＆]+\s*"
    r"|\s*、\s*"
    r"|\s*,\s+)",
    re.IGNORECASE,
)


# Hiragana and CJK ideographs: katakana transcriptions of foreign names never contain these.
_JAPANESE_SCRIPT = re.compile(r"[\u3041-\u3096\u309D-\u309F\u3400-\u4DBF\u4E00-\u9FFF\u3005]")


def normalize(value: str) -> str:
    """Normalize for comparison only (NFKC: half-width kana -> full-width, etc.)."""
    return unicodedata.normalize("NFKC", value).strip()


def has_katakana(value: str) -> bool:
    """True if the value contains at least one katakana letter (after NFKC)."""
    return bool(_KATAKANA_LETTER.search(normalize(value)))


def has_japanese_script(value: str) -> bool:
    """True if the value contains hiragana or kanji (a strong sign of a Japanese name)."""
    return bool(_JAPANESE_SCRIPT.search(normalize(value)))


@dataclass(frozen=True)
class SplitName:
    """Names and the separators between them. ``len(separators) == len(names) - 1``."""

    names: tuple[str, ...]
    separators: tuple[str, ...]

    @property
    def is_collab(self) -> bool:
        return len(self.names) > 1

    def join(self, names: tuple[str, ...] | list[str] | None = None) -> str:
        parts = self.names if names is None else tuple(names)
        if len(parts) != len(self.names):
            msg = "number of names must not change"
            raise ValueError(msg)
        out = parts[0]
        for sep, name in zip(self.separators, parts[1:], strict=True):
            out += sep + name
        return out


def split_collab(value: str) -> SplitName:
    """Split a collaboration string into names, keeping the exact separators.

    Separators that would produce an empty name (leading, trailing or doubled) stay
    inside the neighbouring name, so ``split_collab(s).join() == s`` always holds.
    """
    names: list[str] = []
    seps: list[str] = []
    buf = ""
    pos = 0
    for m in _SEPARATOR.finditer(value):
        buf += value[pos : m.start()]
        pos = m.end()
        if buf.strip() and value[m.end() :].strip():
            names.append(buf)
            seps.append(m.group())
            buf = ""
        else:
            buf += m.group()
    buf += value[pos:]
    if buf.strip() or not names:
        names.append(buf)
    else:
        names[-1] += seps.pop() + buf
    return SplitName(tuple(names), tuple(seps))
