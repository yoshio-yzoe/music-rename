"""Configuration loading (CLI flags > config file > defaults)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, cast

from music_rename.models import ALL_FIELDS, Field

SourceChoice = Literal["itunes", "musickit"]
SOURCE_CHOICES: tuple[SourceChoice, ...] = ("itunes", "musickit")

APP_NAME = "music-rename"
DEFAULT_CONFIG_PATH = Path.home() / ".config" / APP_NAME / "config.toml"
DEFAULT_CACHE_PATH = Path.home() / "Library" / "Caches" / APP_NAME / "cache.sqlite3"
DEFAULT_BACKUP_DIR = Path.home() / "Library" / "Application Support" / APP_NAME / "backups"

ENV_PREFIX = "MUSIC_RENAME_MUSICKIT_"


class ConfigError(Exception):
    """Raised when the configuration is invalid. ``problems`` lists every issue found."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class RateLimits:
    itunes_interval_sec: float = 3.0
    musicbrainz_interval_sec: float = 1.1
    musickit_interval_sec: float = 0.2


@dataclass(frozen=True)
class MatchingConfig:
    album_min: int = 1
    title_min: int = 2
    verify_titles: int = 2  # songs tried when confirming a "medium" name (0 disables)
    verify_country: str = "us"  # storefront whose English credits are compared


@dataclass(frozen=True)
class MusicKitConfig:
    key_path: str = ""
    key_id: str = ""
    team_id: str = ""
    storefront: str = "jp"

    def missing(self) -> list[str]:
        names = {"key_path": self.key_path, "key_id": self.key_id, "team_id": self.team_id}
        return [k for k, v in names.items() if not v]


@dataclass(frozen=True)
class Config:
    review: bool = True
    fields: tuple[Field, ...] = ALL_FIELDS
    source: SourceChoice = "itunes"
    cache_ttl_days: int = 30
    rate_limit: RateLimits = field(default_factory=RateLimits)
    matching: MatchingConfig = field(default_factory=MatchingConfig)
    extra_jp_genres: tuple[str, ...] = ()
    exclude_artists: frozenset[str] = frozenset()
    overrides: dict[str, str] = field(default_factory=dict)
    musickit: MusicKitConfig = field(default_factory=MusicKitConfig)
    cache_path: Path = DEFAULT_CACHE_PATH
    backup_dir: Path = DEFAULT_BACKUP_DIR


@dataclass(frozen=True)
class CliOverrides:
    """Values given on the command line. ``None`` means "not given"."""

    review: bool | None = None
    fields: tuple[Field, ...] | None = None
    source: SourceChoice | None = None


def _table(data: dict[str, object], key: str, problems: list[str]) -> dict[str, object]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        problems.append(f"[{key}] must be a table")
        return {}
    return cast("dict[str, object]", value)


def _bool(data: dict[str, object], key: str, default: bool, problems: list[str]) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        problems.append(f"{key} must be true or false (got {value!r})")
        return default
    return value


def _number(
    data: dict[str, object], key: str, default: float, problems: list[str], *, minimum: float
) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int | float) or value < minimum:
        problems.append(f"{key} must be a number >= {minimum} (got {value!r})")
        return default
    return float(value)


def _int(data: dict[str, object], key: str, default: int, problems: list[str]) -> int:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        problems.append(f"{key} must be a non-negative integer (got {value!r})")
        return default
    return value


def _str(data: dict[str, object], key: str, default: str, problems: list[str]) -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        problems.append(f"{key} must be a string (got {value!r})")
        return default
    return value


def _str_list(data: dict[str, object], key: str, problems: list[str]) -> list[str]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        problems.append(f"{key} must be a list of strings")
        return []
    return [str(v) for v in value]


def parse_fields(values: list[str], problems: list[str]) -> tuple[Field, ...]:
    result: list[Field] = []
    for v in values:
        if v in ALL_FIELDS:
            result.append(v)
        else:
            problems.append(f"unknown field {v!r} (choose from {', '.join(ALL_FIELDS)})")
    if not result and values:
        return ALL_FIELDS
    return tuple(dict.fromkeys(result)) or ALL_FIELDS


def parse_source(value: str, problems: list[str]) -> SourceChoice:
    if value in SOURCE_CHOICES:
        return value
    problems.append(f"unknown source {value!r} (choose from {', '.join(SOURCE_CHOICES)})")
    return "itunes"


def config_from_mapping(data: dict[str, object]) -> Config:
    """Build a :class:`Config` from parsed TOML. Raises :class:`ConfigError`."""
    problems: list[str] = []
    default = Config()

    rl = _table(data, "rate_limit", problems)
    m = _table(data, "matching", problems)
    origin = _table(data, "origin", problems)
    exclude = _table(data, "exclude", problems)
    overrides_raw = _table(data, "overrides", problems)
    mk = _table(data, "musickit", problems)

    overrides: dict[str, str] = {}
    for k, v in overrides_raw.items():
        if isinstance(v, str) and v.strip():
            overrides[k] = v
        else:
            problems.append(f"[overrides] {k!r} must map to a non-empty string")

    fields_value = data.get("fields", list(ALL_FIELDS))
    if isinstance(fields_value, list) and all(isinstance(v, str) for v in fields_value):
        fields = parse_fields([str(v) for v in fields_value], problems)
    else:
        problems.append("fields must be a list of strings")
        fields = ALL_FIELDS

    cfg = Config(
        review=_bool(data, "review", default.review, problems),
        fields=fields,
        source=parse_source(_str(data, "source", default.source, problems), problems),
        cache_ttl_days=_int(data, "cache_ttl_days", default.cache_ttl_days, problems),
        rate_limit=RateLimits(
            itunes_interval_sec=_number(
                rl, "itunes_interval_sec", RateLimits.itunes_interval_sec, problems, minimum=0
            ),
            musicbrainz_interval_sec=_number(
                rl,
                "musicbrainz_interval_sec",
                RateLimits.musicbrainz_interval_sec,
                problems,
                minimum=1.0,
            ),
            musickit_interval_sec=_number(
                rl, "musickit_interval_sec", RateLimits.musickit_interval_sec, problems, minimum=0
            ),
        ),
        matching=MatchingConfig(
            album_min=_int(m, "album_min", MatchingConfig.album_min, problems),
            title_min=_int(m, "title_min", MatchingConfig.title_min, problems),
            verify_titles=_int(m, "verify_titles", MatchingConfig.verify_titles, problems),
            verify_country=_str(m, "verify_country", MatchingConfig.verify_country, problems),
        ),
        extra_jp_genres=tuple(_str_list(origin, "extra_jp_genres", problems)),
        exclude_artists=frozenset(_str_list(exclude, "artists", problems)),
        overrides=overrides,
        cache_path=Path(_str(data, "cache_path", str(DEFAULT_CACHE_PATH), problems)).expanduser(),
        backup_dir=Path(_str(data, "backup_dir", str(DEFAULT_BACKUP_DIR), problems)).expanduser(),
        musickit=MusicKitConfig(
            key_path=_str(mk, "key_path", "", problems),
            key_id=_str(mk, "key_id", "", problems),
            team_id=_str(mk, "team_id", "", problems),
            storefront=_str(mk, "storefront", MusicKitConfig.storefront, problems),
        ),
    )
    if problems:
        raise ConfigError(problems)
    return cfg


def apply_env(cfg: Config, env: dict[str, str]) -> Config:
    """Environment variables override the [musickit] table."""
    mk = cfg.musickit
    return replace(
        cfg,
        musickit=MusicKitConfig(
            key_path=env.get(ENV_PREFIX + "KEY_PATH", mk.key_path),
            key_id=env.get(ENV_PREFIX + "KEY_ID", mk.key_id),
            team_id=env.get(ENV_PREFIX + "TEAM_ID", mk.team_id),
            storefront=mk.storefront,
        ),
    )


def apply_cli(cfg: Config, cli: CliOverrides) -> Config:
    return replace(
        cfg,
        review=cfg.review if cli.review is None else cli.review,
        fields=cfg.fields if cli.fields is None else cli.fields,
        source=cfg.source if cli.source is None else cli.source,
    )


def load_config(
    path: Path | None = None,
    cli: CliOverrides | None = None,
    env: dict[str, str] | None = None,
) -> Config:
    """Load the config file (missing file = defaults), then apply env and CLI overrides."""
    config_path = path or DEFAULT_CONFIG_PATH
    if config_path.exists():
        try:
            with config_path.open("rb") as f:
                data = cast("dict[str, object]", tomllib.load(f))
        except tomllib.TOMLDecodeError as e:
            raise ConfigError([f"{config_path}: {e}"]) from e
        cfg = config_from_mapping(data)
    elif path is not None:
        raise ConfigError([f"config file not found: {path}"])
    else:
        cfg = Config()
    cfg = apply_env(cfg, dict(os.environ) if env is None else env)
    return apply_cli(cfg, cli or CliOverrides())
