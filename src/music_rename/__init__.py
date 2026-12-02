"""music-rename: rename katakana artist names in the macOS Music app."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("music-rename")  # single source of truth: pyproject.toml
except PackageNotFoundError:  # running from a source tree without installing
    __version__ = "0.0.0+unknown"
